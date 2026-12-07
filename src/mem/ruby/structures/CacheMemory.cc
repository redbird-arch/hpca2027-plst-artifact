/*
 * Copyright (c) 2020-2021 ARM Limited
 * All rights reserved
 *
 * The license below extends only to copyright in the software and shall
 * not be construed as granting a license to any other intellectual
 * property including but not limited to intellectual property relating
 * to a hardware implementation of the functionality of the software
 * licensed hereunder.  You may use the software subject to the license
 * terms below provided that you ensure that this notice is replicated
 * unmodified and in its entirety in all distributions of the software,
 * modified or unmodified, in source code or in binary form.
 *
 * Copyright (c) 1999-2012 Mark D. Hill and David A. Wood
 * Copyright (c) 2013 Advanced Micro Devices, Inc.
 * All rights reserved.
 *
 * Redistribution and use in source and binary forms, with or without
 * modification, are permitted provided that the following conditions are
 * met: redistributions of source code must retain the above copyright
 * notice, this list of conditions and the following disclaimer;
 * redistributions in binary form must reproduce the above copyright
 * notice, this list of conditions and the following disclaimer in the
 * documentation and/or other materials provided with the distribution;
 * neither the name of the copyright holders nor the names of its
 * contributors may be used to endorse or promote products derived from
 * this software without specific prior written permission.
 *
 * THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS
 * "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT
 * LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR
 * A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT
 * OWNER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL,
 * SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT
 * LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE,
 * DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY
 * THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
 * (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
 * OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
 */

#include "mem/ruby/structures/CacheMemory.hh"

#include "base/compiler.hh"
#include "base/intmath.hh"
#include "base/logging.hh"
#include "debug/HtmMem.hh"
#include "debug/RubyCache.hh"
#include "debug/RubyCacheTrace.hh"
#include "debug/RubyResourceStalls.hh"
#include "debug/RubyStats.hh"
#include "mem/cache/replacement_policies/weighted_lru_rp.hh"
#include "mem/ruby/protocol/AccessPermission.hh"
#include "mem/ruby/system/RubySystem.hh"

#include <random>

namespace gem5
{

namespace ruby
{

std::ostream&
operator<<(std::ostream& out, const CacheMemory& obj)
{
    obj.print(out);
    out << std::flush;
    return out;
}

CacheMemory::CacheMemory(const Params &p)
    : SimObject(p),
    dataArray(p.dataArrayBanks, p.dataAccessLatency,
              p.start_index_bit, p.ruby_system),
    tagArray(p.tagArrayBanks, p.tagAccessLatency,
             p.start_index_bit, p.ruby_system),
    atomicALUArray(p.atomicALUs, p.atomicLatency *
             p.ruby_system->clockPeriod()),
    cacheMemoryStats(this)
{
    m_cache_size = p.size;
    m_cache_assoc = p.assoc;
    m_cache_expand = p.expand;

    // TSF is opt-in and affects only the configured snoop filter.
    m_tsf_enabled = p.tsf_enabled;
    m_replacementPolicy_ptr = p.replacement_policy;
    m_new_replacement = p.new_replacement_policy;
    m_start_index_bit = p.start_index_bit;
    m_is_instruction_only_cache = p.is_icache;
    m_resource_stalls = p.resourceStalls;
    m_block_size = p.block_size;  // may be 0 at this point. Updated in init()
    m_cs_period = p.context_switch_period * 1000;
    m_cs_window = p.context_switch_window * 1000;
    m_use_occupancy = dynamic_cast<replacement_policy::WeightedLRU*>(
                                    m_replacementPolicy_ptr) ? true : false;
}

void
CacheMemory::init()
{
    if (m_block_size == 0) {
        m_block_size = RubySystem::getBlockSizeBytes();
    }
    m_cache_num_sets = (m_cache_size / m_cache_assoc) / m_block_size;
    assert(m_cache_num_sets > 1);
    m_cache_num_set_bits = floorLog2(m_cache_num_sets);
    assert(m_cache_num_set_bits > 0);
    m_cache_assoc = m_cache_assoc * m_cache_expand;

    m_cache.resize(m_cache_num_sets,
                    std::vector<AbstractCacheEntry*>(m_cache_assoc, nullptr));
    replacement_data.resize(m_cache_num_sets,
                               std::vector<ReplData>(m_cache_assoc, nullptr));
    m_set_pending_addr.resize(m_cache_num_sets);

    // A set-local bitmap accounts for S entries without allocating extra tags.
    if (m_tsf_enabled) {
        fatal_if(m_cache_assoc < 2, "TSF requires at least two ways per set");
        m_tsf_blocked.resize(m_cache_num_sets,
                            std::vector<bool>(m_cache_assoc, false));
    }
    // instantiate all the replacement_data here
    for (int i = 0; i < m_cache_num_sets; i++) {
        for ( int j = 0; j < m_cache_assoc; j++) {
            replacement_data[i][j] =
                                m_replacementPolicy_ptr->instantiateEntry();
        }
    }
    DPRINTF(RubyCache, "init::m_cache_size=%s, m_cache_assoc=%d, expand=%d, m_cache_num_sets=%d, m_cs_period=%lld, m_cs_window=%lld\n"
                     , m_cache_size, m_cache_assoc, m_cache_expand, m_cache_num_sets, m_cs_period, m_cs_window);
    assert(m_cs_window < m_cs_period || m_cs_period == 0);
}

CacheMemory::~CacheMemory()
{
    if (m_replacementPolicy_ptr)
        delete m_replacementPolicy_ptr;
    for (int i = 0; i < m_cache_num_sets; i++) {
        for (int j = 0; j < m_cache_assoc; j++) {
            delete m_cache[i][j];
        }
    }
}

// convert a Address to its location in the cache
int64_t
CacheMemory::addressToCacheSet(Addr address) const
{
    assert(address == makeLineAddress(address));
    return bitSelect(address, m_start_index_bit,
                     m_start_index_bit + m_cache_num_set_bits - 1);
}

// Given a cache index: returns the index of the tag in a set.
// returns -1 if the tag is not found.
int
CacheMemory::findTagInSet(int64_t cacheSet, Addr tag) const
{
    assert(tag == makeLineAddress(tag));
    // search the set for the tags
    auto it = m_tag_index.find(tag);
    if (it != m_tag_index.end())
        if (m_cache[cacheSet][it->second]->m_Permission !=
            AccessPermission_NotPresent)
            return it->second;
    return -1; // Not found
}

// Given a cache index: returns the index of the tag in a set.
// returns -1 if the tag is not found.
int
CacheMemory::findTagInSetIgnorePermissions(int64_t cacheSet,
                                           Addr tag) const
{
    assert(tag == makeLineAddress(tag));
    // search the set for the tags
    auto it = m_tag_index.find(tag);
    if (it != m_tag_index.end())
        return it->second;
    return -1; // Not found
}

// Given an unique cache block identifier (idx): return the valid address
// stored by the cache block.  If the block is invalid/notpresent, the
// function returns the 0 address
Addr
CacheMemory::getAddressAtIdx(int idx) const
{
    Addr tmp(0);

    int set = idx / m_cache_assoc;
    assert(set < m_cache_num_sets);

    int way = idx - set * m_cache_assoc;
    assert (way < m_cache_assoc);

    AbstractCacheEntry* entry = m_cache[set][way];
    if (entry == NULL ||
        entry->m_Permission == AccessPermission_Invalid ||
        entry->m_Permission == AccessPermission_NotPresent) {
        return tmp;
    }
    return entry->m_Address;
}

int
CacheMemory::invalidateASIDPointers(int index, bool cpsd)
{
    int invalidated = 0;
    for (auto &set : m_cache) {
        for (auto *entry : set) {
            // Do not skip transient entries based on access permission.
            if (!entry)
                continue;
            if (cpsd ? entry->isCPSDPointer(index) : entry->isIPSDPointer(index)) {
                if (cpsd)
                    entry->invalidateCPSDPointer(index);
                else
                    entry->invalidateIPSDPointer(index);
                ++invalidated;
            }
        }
    }
    return invalidated;
}

void CacheMemory::profileIPSDAllocation()
{
    cacheMemoryStats.m_ipsd_allocations++;
}

void CacheMemory::profileIPSDEviction(int invalidated)
{
    cacheMemoryStats.m_ipsd_evictions++;
    cacheMemoryStats.m_ipsd_invalidated_dir_ptrs += invalidated;
}

void CacheMemory::profileASIDFallback()
{
    cacheMemoryStats.m_asid_missing_read_fallbacks++;
}

int
CacheMemory::invalidateCPSDPointers(int cpsd_index)
{
    int invalidated = 0;

    for (int set = 0; set < m_cache_num_sets; ++set) {
        for (int way = 0; way < m_cache_assoc; ++way) {
            AbstractCacheEntry* entry = m_cache[set][way];
            if (entry == nullptr ||
                entry->m_Permission == AccessPermission_Invalid ||
                entry->m_Permission == AccessPermission_NotPresent) {
                continue;
            }

            if (entry->isCPSDPointer(cpsd_index)) {
                entry->invalidateCPSDPointer(cpsd_index);
                ++invalidated;
            }
        }
    }

    return invalidated;
}

bool
CacheMemory::tryCacheAccess(Addr address, RubyRequestType type,
                            DataBlock*& data_ptr)
{
    DPRINTF(RubyCache, "trying to access address: %#x\n", address);
    AbstractCacheEntry* entry = lookup(address);
    if (entry != nullptr) {
        // Do we even have a tag match?
        m_replacementPolicy_ptr->touch(entry->replacementData);
        entry->setLastAccess(curTick());
        data_ptr = &(entry->getDataBlk());

        if (entry->m_Permission == AccessPermission_Read_Write) {
            DPRINTF(RubyCache, "Have permission to access address: %#x\n",
                        address);
            return true;
        }
        if ((entry->m_Permission == AccessPermission_Read_Only) &&
            (type == RubyRequestType_LD || type == RubyRequestType_IFETCH)) {
            DPRINTF(RubyCache, "Have permission to access address: %#x\n",
                        address);
            return true;
        }
        // The line must not be accessible
    }
    DPRINTF(RubyCache, "Do not have permission to access address: %#x\n",
                address);
    data_ptr = NULL;
    return false;
}

bool
CacheMemory::testCacheAccess(Addr address, RubyRequestType type,
                             DataBlock*& data_ptr)
{
    DPRINTF(RubyCache, "testing address: %#x\n", address);
    AbstractCacheEntry* entry = lookup(address);
    if (entry != nullptr) {
        // Do we even have a tag match?
        m_replacementPolicy_ptr->touch(entry->replacementData);
        entry->setLastAccess(curTick());
        data_ptr = &(entry->getDataBlk());

        DPRINTF(RubyCache, "have permission for address %#x?: %d\n",
                    address,
                    entry->m_Permission != AccessPermission_NotPresent);
        return entry->m_Permission != AccessPermission_NotPresent;
    }

    DPRINTF(RubyCache, "do not have permission for address %#x\n",
                address);
    data_ptr = NULL;
    return false;
}

// tests to see if an address is present in the cache
bool
CacheMemory::isTagPresent(Addr address) const
{
    const AbstractCacheEntry* const entry = lookup(address);
    if (entry == nullptr) {
        // We didn't find the tag
        DPRINTF(RubyCache, "isTagPresent::No tag match for addr=%x\n", address);
        return false;
    }
    DPRINTF(RubyCache, "isTagPresent::addr=%x found\n", address);
    return true;
}

// Returns true if there is:
//   a) a tag match on this address or there is
//   b) an unused line in the same cache "way"
//   c) cache line has been pending

// TSF capacity includes both tagged TO/TP entries and blocked companion ways.
int
CacheMemory::tsfFreeWays(Addr address) const
{
    assert(m_tsf_enabled);
    const int64_t set = addressToCacheSet(address);
    int free = 0;
    for (int way = 0; way < m_cache_assoc; ++way) {
        const auto *entry = m_cache[set][way];
        if (!m_tsf_blocked[set][way] &&
            (!entry || entry->m_Permission == AccessPermission_NotPresent)) {
            ++free;
        }
    }
    return free;
}

bool
CacheMemory::tsfCacheAvail(Addr address) const
{
    if (isTagPresent(address))
        return true;
    const auto &pending = m_set_pending_addr[addressToCacheSet(address)];
    const int free = tsfFreeWays(address);
    if (pending.count(address))
        return free > 0;
    return free > static_cast<int>(pending.size());
}

// Reserve one otherwise allocatable way before a second sharer is admitted.
// Pending tag misses retain priority over a new companion reservation.
bool
CacheMemory::tsfHasCompanion(Addr address) const
{
    return m_tsf_enabled && m_tsf_companion_ways.count(address) != 0;
}

bool
CacheMemory::tsfTryReserveCompanion(Addr address)
{
    assert(m_tsf_enabled && isTagPresent(address));
    if (tsfHasCompanion(address))
        return true;
    const int64_t set = addressToCacheSet(address);
    if (tsfFreeWays(address) <=
        static_cast<int>(m_set_pending_addr[set].size())) {
        return false;
    }
    for (int way = 0; way < m_cache_assoc; ++way) {
        auto *entry = m_cache[set][way];
        if (!m_tsf_blocked[set][way] &&
            (!entry || entry->m_Permission == AccessPermission_NotPresent)) {
            m_tsf_blocked[set][way] = true;
            m_tsf_companion_ways[address] = way;
            ++cacheMemoryStats.m_tsf_companion_allocations;
            DPRINTF(RubyCache, "TSF reserve: addr=%#x set=%d way=%d\n",
                    address, set, way);
            return true;
        }
    }
    panic("TSF companion allocation lost its free way");
}

void
CacheMemory::tsfReleaseCompanion(Addr address)
{
    if (!m_tsf_enabled)
        return;
    const auto it = m_tsf_companion_ways.find(address);
    if (it == m_tsf_companion_ways.end())
        return;
    const int64_t set = addressToCacheSet(address);
    assert(m_tsf_blocked[set][it->second]);
    m_tsf_blocked[set][it->second] = false;
    DPRINTF(RubyCache, "TSF release: addr=%#x set=%d way=%d\n",
            address, set, it->second);
    m_tsf_companion_ways.erase(it);
    ++cacheMemoryStats.m_tsf_companion_releases;
}

// LRU considers all TO/TP tags, including the requesting private line.
// S reservations cannot be victims; a pending victim is never evicted twice.
Addr
CacheMemory::tsfProbe(Addr address) const
{
    assert(m_tsf_enabled);
    const int64_t set = addressToCacheSet(address);
    AbstractCacheEntry *victim = nullptr;
    AbstractCacheEntry *waiting = nullptr;
    for (int way = 0; way < m_cache_assoc; ++way) {
        auto *entry = m_cache[set][way];
        if (!entry || entry->m_Permission == AccessPermission_NotPresent)
            continue;
        assert(!m_tsf_blocked[set][way]);
        if (entry->m_waitEvict) {
            if (!waiting)
                waiting = entry;
        } else if (!victim || entry->getLastAccess() < victim->getLastAccess()) {
            victim = entry;
        }
    }
    if (victim)
        return victim->m_Address;
    if (waiting)
        return waiting->m_Address;
    const auto &pending = m_set_pending_addr[set];
    if (!pending.empty())
        return pending.begin()->first;
    panic("TSF has no tagged victim or pending allocation in set %d", set);
}

bool
CacheMemory::tsfIsReplacing(Addr address) const
{
    const auto *entry = lookup(address);
    return entry && entry->m_waitEvict;
}

void
CacheMemory::tsfStartReplacement(Addr address)
{
    auto *entry = lookup(address);
    assert(m_tsf_enabled && entry && !entry->m_waitEvict);
    entry->m_waitEvict = true;
}

void
CacheMemory::tsfCompleteReplacement(Addr address)
{
    auto *entry = lookup(address);
    assert(m_tsf_enabled && entry);
    entry->m_waitEvict = false;
}

// Remember the victim an allocation is waiting for, so subsequent requests
// for the same line do not initiate redundant replacements while it is busy.
void
CacheMemory::tsfWaitForWay(Addr address, Addr victim, MachineID requestor)
{
    assert(m_tsf_enabled);
    m_tsf_way_waiters[address] = victim;
    const int64_t set = addressToCacheSet(address);
    if (!isTagPresent(address) &&
        m_set_pending_addr[set].size() < static_cast<size_t>(m_cache_assoc)) {
        savePendingAddr(address, requestor);
    }
}

bool
CacheMemory::tsfWayWaitPending(Addr address)
{
    const auto it = m_tsf_way_waiters.find(address);
    if (it == m_tsf_way_waiters.end())
        return false;
    if (tsfIsReplacing(it->second) ||
        (!isTagPresent(it->second) && isPendingAddr(it->second))) {
        return true;
    }
    m_tsf_way_waiters.erase(it);
    return false;
}

Addr
CacheMemory::tsfWayWaitVictim(Addr address) const
{
    const auto it = m_tsf_way_waiters.find(address);
    assert(it != m_tsf_way_waiters.end());
    return it->second;
}

// These counters are updated only by the TSF-specific controller paths.
void
CacheMemory::profileTSFSharedDelay()
{
    ++cacheMemoryStats.m_tsf_shared_access_delays;
}

void
CacheMemory::profileTSFShrink()
{
    ++cacheMemoryStats.m_tsf_precise_shrinks;
}

void
CacheMemory::profileTSFFullReplacement(bool coarse)
{
    if (coarse)
        ++cacheMemoryStats.m_tsf_coarse_replacements;
    else
        ++cacheMemoryStats.m_tsf_private_replacements;
}

bool
CacheMemory::cacheAvail(Addr address) const
{

    // Existing modes use the original capacity calculation below.
    if (m_tsf_enabled)
        return tsfCacheAvail(address);
    assert(address == makeLineAddress(address));
    int64_t cacheSet = addressToCacheSet(address);
    DPRINTF(RubyCache, "cacheAvail::addr=%x, set=%x, pending size=%d\n"
                     , address, cacheSet, m_set_pending_addr[cacheSet].size());
    assert(m_set_pending_addr[cacheSet].size() <= m_cache_assoc);

    // check set whether address is in the pending
    // for (auto it = m_set_pending_addr[cacheSet].begin(); it != m_set_pending_addr[cacheSet].end();) {
    //     if ((*it).front == address) {
    //         DPRINTF(RubyCache, "cacheAvail::hit pending::addr=%x, set=%x\n"
    //                          , address, cacheSet);
    //         return true;
    //     } else {
    //         it ++;
    //     }
    // }
    auto it = m_set_pending_addr[cacheSet].find(address);
    if (it != m_set_pending_addr[cacheSet].end()) {
        DPRINTF(RubyCache, "cacheAvail::hit pending::addr=%x, set=%x\n"
                         , address, cacheSet);
        return true;
    }

    int set_used_line = 0;
    for (int i = 0; i < m_cache_assoc; i++) {
        AbstractCacheEntry* entry = m_cache[cacheSet][i];
        if (entry != NULL) {
            if (entry->m_Address == address ||
                entry->m_Permission == AccessPermission_NotPresent) {
                // Already in the cache or we found an empty entry
                DPRINTF(RubyCache, "cacheAvail::has free entry::addr=%x, set=%x, pos=%d\n"
                                 , address, cacheSet, i);
                return true;
            }
        } else {
            //return true;
            set_used_line ++;
        }
    }
    DPRINTF(RubyCache, "cacheAvail::addr=%x, set=%x, pending size=%d, set_used_line=%d\n"
                     , address, cacheSet, m_set_pending_addr[cacheSet].size(), set_used_line);
    assert(set_used_line <= m_cache_assoc);
    //assert( (m_set_pending_addr[cacheSet].size() + set_used_line) <= m_cache_assoc);
    return  (set_used_line > m_set_pending_addr[cacheSet].size());
}

bool
CacheMemory::cacheFullbuthasPend(Addr address) {
    assert(address == makeLineAddress(address));
    int64_t cacheSet = addressToCacheSet(address);
    DPRINTF(RubyCache, "cacheFullbuthasPend::addr=%x, set=%x, pending size=%d\n"
                     , address, cacheSet, m_set_pending_addr[cacheSet].size());
    // cache full?
    for (int i = 0; i < m_cache_assoc; i++) {
        AbstractCacheEntry* entry = m_cache[cacheSet][i];
        if (entry == NULL) {
            return false;
        }
    }
    // pending?
    auto it = m_set_pending_addr[cacheSet].find(address);
    if (it != m_set_pending_addr[cacheSet].end()) {
        DPRINTF(RubyCache, "cacheFullbuthasPend::hit pending::addr=%x, set=%x\n"
                         , address, cacheSet);
        return true;
    }
    return false;
}

bool
CacheMemory::cachehasOtherPend(Addr address, MachineID requestor) {
    assert(address == makeLineAddress(address));
    int64_t cacheSet = addressToCacheSet(address);
    DPRINTF(RubyCache, "cachehasOtherPend::addr=%x, set=%x, pending size=%d, requestor=%d\n"
                     , address, cacheSet, m_set_pending_addr[cacheSet].size(), requestor);
    // pending?
    auto it = m_set_pending_addr[cacheSet].find(address);
    if (it != m_set_pending_addr[cacheSet].end()) {
        DPRINTF(RubyCache, "cachehasOtherPend::hit pending::addr=%x, set=%x, pending requestor=%d\n"
                         , address, cacheSet, it->second);
        if (it->second != requestor) {
            return true;
        }
    }
    return false;
}

bool
CacheMemory::cacheBlock(Addr address) {
    assert(address == makeLineAddress(address));
    int64_t cacheSet = addressToCacheSet(address);
    DPRINTF(RubyCache, "cacheBlock::addr=%x, set=%x, pending size=%d\n"
                     , address, cacheSet, m_set_pending_addr[cacheSet].size());
    assert(m_set_pending_addr[cacheSet].size() <= m_cache_assoc);

    if (m_set_pending_addr[cacheSet].size() < m_cache_assoc) {
        return false;
    }
    // for (auto it = m_set_pending_addr[cacheSet].begin(); it != m_set_pending_addr[cacheSet].end();) {
    //     if ((*it) == address) {
    //         DPRINTF(RubyCache, "cacheBlock::hit pending::addr=%x, set=%x\n"
    //                          , address, cacheSet);
    //         return false;
    //     } else {
    //         it ++;
    //     }
    // }
    auto it = m_set_pending_addr[cacheSet].find(address);
    if (it != m_set_pending_addr[cacheSet].end()) {
        DPRINTF(RubyCache, "cacheBlock::hit pending::addr=%x, set=%x\n"
                         , address, cacheSet);
        return false;
    }
    return true;
}

AbstractCacheEntry*
CacheMemory::allocate(Addr address, AbstractCacheEntry *entry)
{
    assert(address == makeLineAddress(address));
    assert(!isTagPresent(address));
    assert(cacheAvail(address));
    DPRINTF(RubyCache, "allocating address: %#x\n", address);
    int64_t cacheSet = addressToCacheSet(address);
    DPRINTF(RubyCache, "allocate::remove pend if need::addr=%x, set=%x, pending size=%d\n"
                     , address, cacheSet, m_set_pending_addr[cacheSet].size());
    assert(m_set_pending_addr[cacheSet].size() <= m_cache_assoc);

    // check set whether address is in the pending
    // for (auto it = m_set_pending_addr[cacheSet].begin(); it != m_set_pending_addr[cacheSet].end();) {
    //     if ((*it)->front == address) {
    //         m_set_pending_addr[cacheSet].erase(it);
    //         break;
    //     } else {
    //         it ++;
    //     }
    // }
    auto it = m_set_pending_addr[cacheSet].find(address);
    if (it != m_set_pending_addr[cacheSet].end()) {
        m_set_pending_addr[cacheSet].erase(it);
    }

    // Find the first open slot
    std::vector<AbstractCacheEntry*> &set = m_cache[cacheSet];
    for (int i = 0; i < m_cache_assoc; i++) {
        // for debug only

        // A TSF S way is unavailable even though it has no tagged entry.
        if (m_tsf_enabled && m_tsf_blocked[cacheSet][i])
            continue;
        if (!set[i]) {
            DPRINTF(RubyCache, "allocate::this pos %d is free \n", i);
        } else {
            DPRINTF(RubyCache, "allocate::this pos %d has addr=%x with permission=%d\n"
                             , i, set[i]->m_Address, set[i]->m_Permission);
        }
        if (!set[i] || set[i]->m_Permission == AccessPermission_NotPresent) {
            if (set[i] && (set[i] != entry)) {
                warn_once("This protocol contains a cache entry handling bug: "
                    "Entries in the cache should never be NotPresent! If\n"
                    "this entry (%#x) is not tracked elsewhere, it will memory "
                    "leak here. Fix your protocol to eliminate these!",
                    address);
            }
            set[i] = entry;  // Init entry
            set[i]->m_Address = address;
            set[i]->m_Permission = AccessPermission_Invalid;
            DPRINTF(RubyCache, "Allocate clearing lock for addr: 0x%x\n",
                    address);
            set[i]->m_locked = -1;
            m_tag_index[address] = i;
            set[i]->setPosition(cacheSet, i);
            //set[i]->replacementData = replacement_data[cacheSet][i];
            set[i]->setLastAccess(curTick());

            // Call reset function here to set initial value for different
            // replacement policies.
            //m_replacementPolicy_ptr->reset(entry->replacementData);

            return entry;
        }
    }
    panic("Allocate didn't find an available entry");
}

void
CacheMemory::deallocate(Addr address)
{
    DPRINTF(RubyCache, "deallocating address: %#x\n", address);
    AbstractCacheEntry* entry = lookup(address);
    assert(entry != nullptr);
    //m_replacementPolicy_ptr->invalidate(entry->replacementData);
    uint32_t cache_set = entry->getSet();
    uint32_t way = entry->getWay();

    // Full eviction releases both TO/TP and its optional S reservation.
    if (m_tsf_enabled) {
        tsfReleaseCompanion(address);
        m_tsf_way_waiters.erase(address);
    }
    entry->setLastAccess(0);
    delete entry;
    m_cache[cache_set][way] = NULL;
    m_tag_index.erase(address);
}

// Returns with the physical address of the conflicting cache line
Addr
CacheMemory::cacheProbe(Addr address) const
{

    // TSF uses the same tag LRU for misses and private-to-shared growth.
    if (m_tsf_enabled)
        return tsfProbe(address);
    assert(address == makeLineAddress(address));
    assert(!cacheAvail(address));

    int64_t cacheSet = addressToCacheSet(address);
    std::vector<ReplaceableEntry*> candidates;
    DPRINTF(RubyCache, "cacheProbe::cacheSet=%d\n", cacheSet);
    // use new replacement policy to deter victim
    if (m_new_replacement == 0) {
        Tick least_tick = curTick() + 1;
        int victim_pos = m_cache_assoc;
        //auto least_tick_iter = m_cache[cacheSet].end();
        //for (auto it = m_cache[cacheSet].begin(); it != m_cache[cacheSet].end(); it ++) {
        //for (auto it : m_cache[cacheSet]) {
        for (int i = 0; i < m_cache_assoc; i ++) {
            if (m_cache[cacheSet][i] != NULL) {
                DPRINTF(RubyCache, "cacheProbe::addr=%x, pos=%d, lastAccess=%lld, waitEvict=%d\n"
                                 , m_cache[cacheSet][i]->m_Address, i
                                 , m_cache[cacheSet][i]->getLastAccess()
                                 , m_cache[cacheSet][i]->m_waitEvict);
                assert(m_cache[cacheSet][i]->getLastAccess() < curTick() + 1);
                if (m_cache[cacheSet][i]->getLastAccess() < least_tick) {
                    least_tick = m_cache[cacheSet][i]->getLastAccess();
                    victim_pos = i;
                }
            } else {
                DPRINTF(RubyCache, "cacheProbe::entry is null, pos=%d\n", i);
            }
        }
        assert(victim_pos < m_cache_assoc);
        assert(m_cache[cacheSet][victim_pos] != NULL);
        assert(m_cache[cacheSet][victim_pos]->getLastAccess() < curTick() + 1);
        m_cache[cacheSet][victim_pos]->m_waitEvict = true;
        return m_cache[cacheSet][victim_pos]->m_Address;

    } else if (m_new_replacement == 1) {
        // LRU with waitEvict
        Tick least_tick = curTick() + 1;
        int victim_pos = m_cache_assoc;
        //auto least_tick_iter = m_cache[cacheSet].end();
        //for (auto it = m_cache[cacheSet].begin(); it != m_cache[cacheSet].end(); it ++) {
        //for (auto it : m_cache[cacheSet]) {
        for (int i = 0; i < m_cache_assoc; i ++) {
            if (m_cache[cacheSet][i] != NULL) {
                DPRINTF(RubyCache, "cacheProbe::addr=%x, pos=%d, lastAccess=%lld, waitEvict=%d\n"
                                 , m_cache[cacheSet][i]->m_Address, i
                                 , m_cache[cacheSet][i]->getLastAccess()
                                 , m_cache[cacheSet][i]->m_waitEvict);
                assert(m_cache[cacheSet][i]->getLastAccess() < curTick() + 1);
                if (m_cache[cacheSet][i]->getLastAccess() < least_tick &&
                   !m_cache[cacheSet][i]->m_waitEvict) {
                    least_tick = m_cache[cacheSet][i]->getLastAccess();
                    victim_pos = i;
                }
            } else {
                DPRINTF(RubyCache, "cacheProbe::entry is null, pos=%d\n", i);
            }
        }
        assert(victim_pos <= m_cache_assoc);
        if (victim_pos == m_cache_assoc) {
            // means all entry is null
            assert(m_set_pending_addr[cacheSet].size() > 0);
            Addr victim = m_set_pending_addr[cacheSet].begin()->first;
            // TODO:switch to the end
            return victim;
        }
        assert(m_cache[cacheSet][victim_pos] != NULL);
        assert(m_cache[cacheSet][victim_pos]->getLastAccess() < curTick() + 1);
        assert(!m_cache[cacheSet][victim_pos]->m_waitEvict);
        m_cache[cacheSet][victim_pos]->m_waitEvict = true;
        return m_cache[cacheSet][victim_pos]->m_Address;
    } else {
        assert(false);
    }
    // for (int i = 0; i < m_cache_assoc; i++) {
    //     candidates.push_back(static_cast<ReplaceableEntry*>(
    //                                                    m_cache[cacheSet][i]));
    // }
    // return m_cache[cacheSet][m_replacementPolicy_ptr->
    //                     getVictim(candidates)->getWay()]->m_Address;
    return 0;
}

// looks an address up in the cache
AbstractCacheEntry*
CacheMemory::lookup(Addr address)
{
    assert(address == makeLineAddress(address));
    int64_t cacheSet = addressToCacheSet(address);
    int loc = findTagInSet(cacheSet, address);
    if (loc == -1) return NULL;
    return m_cache[cacheSet][loc];
}

// looks an address up in the cache
const AbstractCacheEntry*
CacheMemory::lookup(Addr address) const
{
    assert(address == makeLineAddress(address));
    int64_t cacheSet = addressToCacheSet(address);
    int loc = findTagInSet(cacheSet, address);
    if (loc == -1) return NULL;
    return m_cache[cacheSet][loc];
}

// Sets the most recently used bit for a cache block
void
CacheMemory::setMRU(Addr address)
{
    AbstractCacheEntry* entry = lookup(makeLineAddress(address));
    if (entry != nullptr) {
        //m_replacementPolicy_ptr->touch(entry->replacementData);
        entry->setLastAccess(curTick());
    }
}

void
CacheMemory::setMRU(AbstractCacheEntry *entry)
{
    assert(entry != nullptr);
    //m_replacementPolicy_ptr->touch(entry->replacementData);
    entry->setLastAccess(curTick());
}

void
CacheMemory::setMRU(Addr address, int occupancy)
{
    assert(false);
    // AbstractCacheEntry* entry = lookup(makeLineAddress(address));
    // if (entry != nullptr) {
    //     // m_use_occupancy can decide whether we are using WeightedLRU
    //     // replacement policy. Depending on different replacement policies,
    //     // use different touch() function.
    //     if (m_use_occupancy) {
    //         static_cast<replacement_policy::WeightedLRU*>(
    //             m_replacementPolicy_ptr)->touch(
    //             entry->replacementData, occupancy);
    //     } else {
    //         m_replacementPolicy_ptr->touch(entry->replacementData);
    //     }
    //     entry->setLastAccess(curTick());
    // }
}

int
CacheMemory::getReplacementWeight(int64_t set, int64_t loc)
{
    assert(set < m_cache_num_sets);
    assert(loc < m_cache_assoc);
    int ret = 0;
    if (m_cache[set][loc] != NULL) {
        ret = m_cache[set][loc]->getNumValidBlocks();
        assert(ret >= 0);
    }

    return ret;
}

void
CacheMemory::recordCacheContents(int cntrl, CacheRecorder* tr) const
{
    uint64_t warmedUpBlocks = 0;
    [[maybe_unused]] uint64_t totalBlocks = (uint64_t)m_cache_num_sets *
                                         (uint64_t)m_cache_assoc;

    for (int i = 0; i < m_cache_num_sets; i++) {
        for (int j = 0; j < m_cache_assoc; j++) {
            if (m_cache[i][j] != NULL) {
                AccessPermission perm = m_cache[i][j]->m_Permission;
                RubyRequestType request_type = RubyRequestType_NULL;
                if (perm == AccessPermission_Read_Only) {
                    if (m_is_instruction_only_cache) {
                        request_type = RubyRequestType_IFETCH;
                    } else {
                        request_type = RubyRequestType_LD;
                    }
                } else if (perm == AccessPermission_Read_Write) {
                    request_type = RubyRequestType_ST;
                }

                if (request_type != RubyRequestType_NULL) {
                    Tick lastAccessTick;
                    lastAccessTick = m_cache[i][j]->getLastAccess();
                    tr->addRecord(cntrl, m_cache[i][j]->m_Address,
                                  0, request_type, lastAccessTick,
                                  m_cache[i][j]->getDataBlk());
                    warmedUpBlocks++;
                }
            }
        }
    }

    DPRINTF(RubyCacheTrace, "%s: %lli blocks of %lli total blocks"
            "recorded %.2f%% \n", name().c_str(), warmedUpBlocks,
            totalBlocks, (float(warmedUpBlocks) / float(totalBlocks)) * 100.0);
}

void
CacheMemory::print(std::ostream& out) const
{
    out << "Cache dump: " << name() << std::endl;
    for (int i = 0; i < m_cache_num_sets; i++) {
        for (int j = 0; j < m_cache_assoc; j++) {
            if (m_cache[i][j] != NULL) {
                out << "  Index: " << i
                    << " way: " << j
                    << " entry: " << *m_cache[i][j] << std::endl;
            } else {
                out << "  Index: " << i
                    << " way: " << j
                    << " entry: NULL" << std::endl;
            }
        }
    }
}

void
CacheMemory::printData(std::ostream& out) const
{
    out << "printData() not supported" << std::endl;
}

void
CacheMemory::setLocked(Addr address, int context)
{
    DPRINTF(RubyCache, "Setting Lock for addr: %#x to %d\n", address, context);
    AbstractCacheEntry* entry = lookup(address);
    assert(entry != nullptr);
    entry->setLocked(context);
}

void
CacheMemory::clearLocked(Addr address)
{
    DPRINTF(RubyCache, "Clear Lock for addr: %#x\n", address);
    AbstractCacheEntry* entry = lookup(address);
    assert(entry != nullptr);
    entry->clearLocked();
}

void
CacheMemory::clearLockedAll(int context)
{
    // iterate through every set and way to get a cache line
    for (auto i = m_cache.begin(); i != m_cache.end(); ++i) {
        std::vector<AbstractCacheEntry*> set = *i;
        for (auto j = set.begin(); j != set.end(); ++j) {
            AbstractCacheEntry *line = *j;
            if (line && line->isLocked(context)) {
                DPRINTF(RubyCache, "Clear Lock for addr: %#x\n",
                    line->m_Address);
                line->clearLocked();
            }
        }
    }
}

bool
CacheMemory::isLocked(Addr address, int context)
{
    AbstractCacheEntry* entry = lookup(address);
    assert(entry != nullptr);
    DPRINTF(RubyCache, "Testing Lock for addr: %#llx cur %d con %d\n",
            address, entry->m_locked, context);
    return entry->isLocked(context);
}

void
CacheMemory::savePendingAddr(Addr address, MachineID machineID)
{
    assert(address == makeLineAddress(address));
    if (isTagPresent(address)) {
        return;
    }
    //assert(cacheAvail(address));

    // Find the first open slot
    int64_t cacheSet = addressToCacheSet(address);
    DPRINTF(RubyCache, "savePendingAddr::addr=%x, set=%x, pending size=%d\n"
                     , address, cacheSet, m_set_pending_addr[cacheSet].size());
    assert(m_set_pending_addr[cacheSet].size() <= m_cache_assoc);
    // check set whether address is in the pending
    // for (auto it = m_set_pending_addr[cacheSet].begin(); it != m_set_pending_addr[cacheSet].end();) {
    //     if ((*it) == address) {
    //         return;
    //     } else {
    //         it ++;
    //     }
    // }
    auto it = m_set_pending_addr[cacheSet].find(address);
    if (it != m_set_pending_addr[cacheSet].end()) {
        return;
    }
    //m_set_pending_addr[cacheSet].push_back(address);
    m_set_pending_addr[cacheSet][address] = machineID;
}

bool
CacheMemory::isPendingAddr(Addr address) {
    assert(address == makeLineAddress(address));
    int64_t cacheSet = addressToCacheSet(address);
    DPRINTF(RubyCache, "isPendingAddr::addr=%x, set=%x, pending size=%d\n"
                     , address, cacheSet, m_set_pending_addr[cacheSet].size());
    // for (auto it = m_set_pending_addr[cacheSet].begin(); it != m_set_pending_addr[cacheSet].end();) {
    //     if ((*it) == address) {
    //         return true;
    //     }
    // }
    auto it = m_set_pending_addr[cacheSet].find(address);
    if (it != m_set_pending_addr[cacheSet].end()) {
        return true;
    }
    return false;
}

void
CacheMemory::removePendingAddr(Addr address) {
    assert(address == makeLineAddress(address));
    int64_t cacheSet = addressToCacheSet(address);
    DPRINTF(RubyCache, "removePendingAddr::addr=%x, set=%x, pending size=%d\n"
                     , address, cacheSet, m_set_pending_addr[cacheSet].size());
    assert(m_set_pending_addr[cacheSet].size() <= m_cache_assoc);

    // check set whether address is in the pending
    // for (auto it = m_set_pending_addr[cacheSet].begin(); it != m_set_pending_addr[cacheSet].end();) {
    //     if ((*it) == address) {
    //         m_set_pending_addr[cacheSet].erase(it);
    //         return;
    //     } else {
    //         it ++;
    //     }
    // }
    auto it = m_set_pending_addr[cacheSet].find(address);
    if (it != m_set_pending_addr[cacheSet].end()) {
        m_set_pending_addr[cacheSet].erase(it);
    }
}

CacheMemory::
CacheMemoryStats::CacheMemoryStats(statistics::Group *parent)
    : statistics::Group(parent),
      ADD_STAT(numDataArrayReads, "Number of data array reads"),
      ADD_STAT(numDataArrayWrites, "Number of data array writes"),
      ADD_STAT(numTagArrayReads, "Number of tag array reads"),
      ADD_STAT(numTagArrayWrites, "Number of tag array writes"),
      ADD_STAT(numTagArrayStalls, "Number of stalls caused by tag array"),
      ADD_STAT(numDataArrayStalls, "Number of stalls caused by data array"),
      ADD_STAT(numAtomicALUOperations, "Number of atomic ALU operations"),
      ADD_STAT(numAtomicALUArrayStalls, "Number of stalls caused by atomic ALU array"),
      ADD_STAT(htmTransCommitReadSet, "Read set size of a committed "
                                      "transaction"),
      ADD_STAT(htmTransCommitWriteSet, "Write set size of a committed "
                                       "transaction"),
      ADD_STAT(htmTransAbortReadSet, "Read set size of a aborted transaction"),
      ADD_STAT(htmTransAbortWriteSet, "Write set size of a aborted "
                                      "transaction"),
      ADD_STAT(m_demand_hits, "Number of cache demand hits"),
      ADD_STAT(m_demand_misses, "Number of cache demand misses"),
      ADD_STAT(m_demand_accesses, "Number of cache demand accesses",
               m_demand_hits + m_demand_misses),
      ADD_STAT(m_prefetch_hits, "Number of cache prefetch hits"),
      ADD_STAT(m_prefetch_misses, "Number of cache prefetch misses"),
      ADD_STAT(m_prefetch_accesses, "Number of cache prefetch accesses",
               m_prefetch_hits + m_prefetch_misses),
      ADD_STAT(m_accessModeType, ""),
      ADD_STAT(m_evictions, "Number of evictions"),
      ADD_STAT(m_ipsd_allocations, "ASID-tagged IPSD allocations"),
      ADD_STAT(m_ipsd_evictions, "ASID-tagged IPSD capacity evictions"),
      ADD_STAT(m_ipsd_invalidated_dir_ptrs,
               "Direct and CPSD directory pointers retired by IPSD eviction"),
      ADD_STAT(m_asid_missing_read_fallbacks,
               "Read-pointer updates falling back due to missing ASID"),
      ADD_STAT(m_cpsd_evictions, "Number of CPSD entry evictions"),
      ADD_STAT(m_cpsd_invalidated_dir_ptrs,
               "Number of directory PPtrs invalidated by CPSD evictions"),
      ADD_STAT(m_cpsd_allocations, "Number of CPSD entry allocations"),
      ADD_STAT(m_cpsd_valid_entries,
               "Distribution of valid CPSD entries sampled after allocation"),

      // TSF diagnostics are zero in every pre-existing directory mode.
      ADD_STAT(m_tsf_companion_allocations, "TSF S-way reservations"),
      ADD_STAT(m_tsf_companion_releases, "TSF S-way releases"),
      ADD_STAT(m_tsf_shared_access_delays, "TSF shared accesses delayed one cycle"),
      ADD_STAT(m_tsf_precise_shrinks, "TSF exact TP entries reduced to TO"),
      ADD_STAT(m_tsf_private_replacements, "TSF TO entries fully replaced"),
      ADD_STAT(m_tsf_coarse_replacements, "TSF CV TP/S pairs fully replaced"),
      ADD_STAT(m_evict_putx, "snoops for write"),
      ADD_STAT(m_evict_dir_evict, "snoops for directory eviction"),
      ADD_STAT(m_evict_dir_evict_dirty, "Number of evictions from directory eviction and is dirty"),
      ADD_STAT(m_evict_share, "snoops for read share"),
      ADD_STAT(m_snoop_num, "snoops number"),
      ADD_STAT(m_remained_entry_0, "remained entry is 0"),
      ADD_STAT(m_remained_entry_1, "remained entry is 1"),
      ADD_STAT(m_remained_entry_2, "remained entry is 2"),
      ADD_STAT(m_remained_entry_3_8, "remained entry is 3 to 8"),
      ADD_STAT(m_remained_entry_8_, "remained entry is over 8"),
      ADD_STAT(m_share_times, "MT state share times"),
      ADD_STAT(m_sharer_num_1, "evict entry has 1 sharer"),
      ADD_STAT(m_sharer_num_2, "evict entry has 2 sharers"),
      ADD_STAT(m_sharer_num_3, "evict entry has 3 sharers"),
      ADD_STAT(m_sharer_num_4, "evict entry has 4 sharers"),
      ADD_STAT(m_sharer_num_5_8, "evict entry has over 4 sharers but less then 8"),
      ADD_STAT(m_sharer_num_9_, "evict entry has over 8 sharers")
{
    numDataArrayReads
        .flags(statistics::nozero);

    numDataArrayWrites
        .flags(statistics::nozero);

    numTagArrayReads
        .flags(statistics::nozero);

    numTagArrayWrites
        .flags(statistics::nozero);

    numTagArrayStalls
        .flags(statistics::nozero);

    numDataArrayStalls
        .flags(statistics::nozero);

    numAtomicALUOperations
        .flags(statistics::nozero);

    numAtomicALUArrayStalls
        .flags(statistics::nozero);

    htmTransCommitReadSet
        .init(8)
        .flags(statistics::pdf | statistics::dist | statistics::nozero |
            statistics::nonan);

    htmTransCommitWriteSet
        .init(8)
        .flags(statistics::pdf | statistics::dist | statistics::nozero |
            statistics::nonan);

    htmTransAbortReadSet
        .init(8)
        .flags(statistics::pdf | statistics::dist | statistics::nozero |
            statistics::nonan);

    htmTransAbortWriteSet
        .init(8)
        .flags(statistics::pdf | statistics::dist | statistics::nozero |
            statistics::nonan);

    m_prefetch_hits
        .flags(statistics::nozero);

    m_prefetch_misses
        .flags(statistics::nozero);

    m_prefetch_accesses
        .flags(statistics::nozero);

    m_accessModeType
        .init(RubyRequestType_NUM)
        .flags(statistics::pdf | statistics::total);

    for (int i = 0; i < RubyAccessMode_NUM; i++) {
        m_accessModeType
            .subname(i, RubyAccessMode_to_string(RubyAccessMode(i)))
            .flags(statistics::nozero)
            ;
    }

    m_cpsd_valid_entries
        .init(0, 1024, 1)
        .flags(statistics::pdf | statistics::dist | statistics::nozero |
            statistics::nonan);
}

// assumption: SLICC generated files will only call this function
// once **all** resources are granted
void
CacheMemory::recordRequestType(CacheRequestType requestType, Addr addr)
{
    DPRINTF(RubyStats, "Recorded statistic: %s\n",
            CacheRequestType_to_string(requestType));
    switch(requestType) {
    case CacheRequestType_DataArrayRead:
        if (m_resource_stalls)
            dataArray.reserve(addressToCacheSet(addr));
        cacheMemoryStats.numDataArrayReads++;
        return;
    case CacheRequestType_DataArrayWrite:
        if (m_resource_stalls)
            dataArray.reserve(addressToCacheSet(addr));
        cacheMemoryStats.numDataArrayWrites++;
        return;
    case CacheRequestType_TagArrayRead:
        if (m_resource_stalls)
            tagArray.reserve(addressToCacheSet(addr));
        cacheMemoryStats.numTagArrayReads++;
        return;
    case CacheRequestType_TagArrayWrite:
        if (m_resource_stalls)
            tagArray.reserve(addressToCacheSet(addr));
        cacheMemoryStats.numTagArrayWrites++;
        return;
    case CacheRequestType_AtomicALUOperation:
        if (m_resource_stalls)
            atomicALUArray.reserve(addr);
        cacheMemoryStats.numAtomicALUOperations++;
        return;
    default:
        warn("CacheMemory access_type not found: %s",
             CacheRequestType_to_string(requestType));
    }
}

bool
CacheMemory::checkResourceAvailable(CacheResourceType res, Addr addr)
{
    if (!m_resource_stalls) {
        return true;
    }

    if (res == CacheResourceType_TagArray) {
        if (tagArray.tryAccess(addressToCacheSet(addr))) return true;
        else {
            DPRINTF(RubyResourceStalls,
                    "Tag array stall on addr %#x in set %d\n",
                    addr, addressToCacheSet(addr));
            cacheMemoryStats.numTagArrayStalls++;
            return false;
        }
    } else if (res == CacheResourceType_DataArray) {
        if (dataArray.tryAccess(addressToCacheSet(addr))) return true;
        else {
            DPRINTF(RubyResourceStalls,
                    "Data array stall on addr %#x in set %d\n",
                    addr, addressToCacheSet(addr));
            cacheMemoryStats.numDataArrayStalls++;
            return false;
        }
    } else if (res == CacheResourceType_AtomicALUArray) {
        if (atomicALUArray.tryAccess(addr)) return true;
        else {
            DPRINTF(RubyResourceStalls,
                    "Atomic ALU array stall on addr %#x in line address %#x\n",
                    addr, makeLineAddress(addr));
            cacheMemoryStats.numAtomicALUArrayStalls++;
            return false;
        }
    } else {
        panic("Unrecognized cache resource type.");
    }
}

bool
CacheMemory::isBlockInvalid(int64_t cache_set, int64_t loc)
{
  return (m_cache[cache_set][loc]->m_Permission == AccessPermission_Invalid);
}

bool
CacheMemory::isBlockNotBusy(int64_t cache_set, int64_t loc)
{
  return (m_cache[cache_set][loc]->m_Permission != AccessPermission_Busy);
}

/* hardware transactional memory */

void
CacheMemory::htmAbortTransaction()
{
    uint64_t htmReadSetSize = 0;
    uint64_t htmWriteSetSize = 0;

    // iterate through every set and way to get a cache line
    for (auto i = m_cache.begin(); i != m_cache.end(); ++i)
    {
        std::vector<AbstractCacheEntry*> set = *i;

        for (auto j = set.begin(); j != set.end(); ++j)
        {
            AbstractCacheEntry *line = *j;

            if (line != nullptr) {
                htmReadSetSize += (line->getInHtmReadSet() ? 1 : 0);
                htmWriteSetSize += (line->getInHtmWriteSet() ? 1 : 0);
                if (line->getInHtmWriteSet()) {
                    line->invalidateEntry();
                }
                line->setInHtmWriteSet(false);
                line->setInHtmReadSet(false);
                line->clearLocked();
            }
        }
    }

    cacheMemoryStats.htmTransAbortReadSet.sample(htmReadSetSize);
    cacheMemoryStats.htmTransAbortWriteSet.sample(htmWriteSetSize);
    DPRINTF(HtmMem, "htmAbortTransaction: read set=%u write set=%u\n",
        htmReadSetSize, htmWriteSetSize);
}

void
CacheMemory::htmCommitTransaction()
{
    uint64_t htmReadSetSize = 0;
    uint64_t htmWriteSetSize = 0;

    // iterate through every set and way to get a cache line
    for (auto i = m_cache.begin(); i != m_cache.end(); ++i)
    {
        std::vector<AbstractCacheEntry*> set = *i;

        for (auto j = set.begin(); j != set.end(); ++j)
        {
            AbstractCacheEntry *line = *j;
            if (line != nullptr) {
                htmReadSetSize += (line->getInHtmReadSet() ? 1 : 0);
                htmWriteSetSize += (line->getInHtmWriteSet() ? 1 : 0);
                line->setInHtmWriteSet(false);
                line->setInHtmReadSet(false);
                line->clearLocked();
             }
        }
    }

    cacheMemoryStats.htmTransCommitReadSet.sample(htmReadSetSize);
    cacheMemoryStats.htmTransCommitWriteSet.sample(htmWriteSetSize);
    DPRINTF(HtmMem, "htmCommitTransaction: read set=%u write set=%u\n",
        htmReadSetSize, htmWriteSetSize);
}

void
CacheMemory::profileDemandHit()
{
    cacheMemoryStats.m_demand_hits++;
}

void
CacheMemory::profileDemandMiss()
{
    cacheMemoryStats.m_demand_misses++;
}

void
CacheMemory::profilePrefetchHit()
{
    cacheMemoryStats.m_prefetch_hits++;
}

void
CacheMemory::profilePrefetchMiss()
{
    cacheMemoryStats.m_prefetch_misses++;
}

void
CacheMemory::profileEvictions()
{
    cacheMemoryStats.m_evictions++;
}

void
CacheMemory::profileCPSDEviction()
{
    cacheMemoryStats.m_cpsd_evictions++;
}

void
CacheMemory::profileCPSDInvalidatedDirPtrs(int num)
{
    cacheMemoryStats.m_cpsd_invalidated_dir_ptrs += num;
}

void
CacheMemory::profileCPSDAllocation()
{
    cacheMemoryStats.m_cpsd_allocations++;
}

void
CacheMemory::profileCPSDValidEntries(int num)
{
    assert(num >= 0);
    cacheMemoryStats.m_cpsd_valid_entries.sample(num);
}

void
CacheMemory::profileBIDirty()
{
    cacheMemoryStats.m_evict_dir_evict_dirty++;
}

void
CacheMemory::profileEvictionsType(int type)
{
    if (type == 1) {
        cacheMemoryStats.m_evict_putx++;
    } else if (type == 2) {
        cacheMemoryStats.m_evict_dir_evict++;
    } else if (type == 3) {
        cacheMemoryStats.m_evict_share++;
    } else {
        assert(0);
    }
}

void
CacheMemory::profileRemainedEntry(Addr address)
{
    assert(address == makeLineAddress(address));
    int64_t cacheSet = addressToCacheSet(address);
    assert(m_set_pending_addr[cacheSet].size() <= m_cache_assoc);

    int set_unused_line = 0;
    for (int i = 0; i < m_cache_assoc; i++) {
        AbstractCacheEntry* entry = m_cache[cacheSet][i];
        if (entry == NULL) {
            set_unused_line ++;
        } else if (entry->m_Permission == AccessPermission_NotPresent ||
                   entry->m_waitEvict) {
            set_unused_line ++;
        }
    }
    assert(set_unused_line <= m_cache_assoc);
    
    if (set_unused_line <= m_set_pending_addr[cacheSet].size()) {
        cacheMemoryStats.m_remained_entry_0 ++;
    } else if ((set_unused_line - m_set_pending_addr[cacheSet].size()) == 1) {
        cacheMemoryStats.m_remained_entry_1 ++;
    } else if ((set_unused_line - m_set_pending_addr[cacheSet].size()) == 2) {
        cacheMemoryStats.m_remained_entry_2 ++;
    } else if ((set_unused_line - m_set_pending_addr[cacheSet].size()) > 8) {
        cacheMemoryStats.m_remained_entry_8_ ++;
    } else {
        cacheMemoryStats.m_remained_entry_3_8 ++;
    }
}

void
CacheMemory::profileSharersNum(int num) {
    assert(num > 0);
    if (num == 1) {
        cacheMemoryStats.m_sharer_num_1 ++;
    } else if (num == 2) {
        cacheMemoryStats.m_sharer_num_2 ++;
    } else if (num == 3) {
        cacheMemoryStats.m_sharer_num_3 ++;
    } else if (num == 4) {
        cacheMemoryStats.m_sharer_num_4 ++;
    } else if (num > 4 && num < 9) {
        cacheMemoryStats.m_sharer_num_5_8 ++;
    } else {
        cacheMemoryStats.m_sharer_num_9_ ++;
    }
}

void
CacheMemory::profileShareTimes() {
    cacheMemoryStats.m_share_times ++;
}

void
CacheMemory::profileSnoopNum(int num) {
    assert(num > 0);
    cacheMemoryStats.m_snoop_num += num;
}

bool
CacheMemory::isContextSwitch() {
    // This is temporily function in Cache
    // for IPST context switch test
    if (m_cs_period == 0) {
        return false;
    }
    
    if (curTick() % m_cs_period >= m_cs_window) {
        return false;
    }

    static std::random_device rd;
    static std::mt19937 gen(rd());
    static std::uniform_int_distribution<> dis(0, 255);
    
    return dis(gen) == 0;
}

} // namespace ruby
} // namespace gem5
