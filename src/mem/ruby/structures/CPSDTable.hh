/*
 * CPSDTable tracks cross-process sharer groups for the PLST prototype.
 */

#ifndef __MEM_RUBY_STRUCTURES_CPSDTABLE_HH__
#define __MEM_RUBY_STRUCTURES_CPSDTABLE_HH__

#include <algorithm>
#include <cassert>
#include <cstdint>
#include <iostream>
#include <limits>
#include <vector>

#include "mem/ruby/common/MachineID.hh"
#include "mem/ruby/common/NetDest.hh"
#include "mem/ruby/structures/CacheMemory.hh"

namespace gem5
{

namespace ruby
{

class CPSDTable
{
  public:
    struct Entry
    {
        bool valid = false;
        std::vector<bool> ipsd_group;
        NetDest sharers;
        uint64_t last_touch = 0;
    };

    CPSDTable(int cpsd_num, int l1_num, int pcs_num, int asid_entries = 0)
        : m_l1_num(l1_num), m_pcs_num(pcs_num), m_timestamp(0)
    {
        assert(cpsd_num > 0);
        assert(m_l1_num > 0);
        assert(m_pcs_num > 0);
        assert((m_l1_num % m_pcs_num) == 0);

        assert(asid_entries >= 0);
        m_ipsd_entries = asid_entries > 0 ? asid_entries : m_l1_num / m_pcs_num;
        assert(m_ipsd_entries > 0);

        m_entries.resize(cpsd_num);
        for (auto& entry : m_entries) {
            entry.ipsd_group.resize(m_ipsd_entries, false);
        }
    }

    // Only the explicitly idealized, unbounded IPSD model grows this vector.
    void ensureIPSDCapacity(int capacity)
    {
        if (capacity <= m_ipsd_entries)
            return;
        for (auto &entry : m_entries)
            entry.ipsd_group.resize(capacity, false);
        m_ipsd_entries = capacity;
    }

    // Retire every CPSD group containing a slot BEFORE that slot is reused.
    // Include transient/Invalid-permission directory entries in the scan.
    int invalidateIPSD(int ipsd_index, CacheMemory &directory)
    {
        int invalidated = 0;
        for (int i = 0; i < size(); ++i) {
            if (hasIPSD(i, ipsd_index)) {
                invalidated += directory.invalidateASIDPointers(i, true);
                m_entries[i].valid = false;
                m_entries[i].sharers.clear();
                std::fill(m_entries[i].ipsd_group.begin(),
                          m_entries[i].ipsd_group.end(), false);
            }
        }
        return invalidated;
    }

    int size() const { return m_entries.size(); }

    int
    validEntries() const
    {
        int valid = 0;
        for (const auto& entry : m_entries) {
            if (entry.valid) {
                ++valid;
            }
        }
        return valid;
    }

    bool
    isIndexValid(int index) const
    {
        return index >= 0 && index < static_cast<int>(m_entries.size());
    }

    bool
    isIPSDIndexValid(int index) const
    {
        return index >= 0 && index < m_ipsd_entries;
    }

    bool
    isValid(int index) const
    {
        return isIndexValid(index) && m_entries[index].valid;
    }

    bool
    hasIPSD(int index, int ipsd_index) const
    {
        return isValid(index) && isIPSDIndexValid(ipsd_index) &&
            m_entries[index].ipsd_group[ipsd_index];
    }

    bool
    covers(int index, int ipsd_a, int ipsd_b) const
    {
        return hasIPSD(index, ipsd_a) && hasIPSD(index, ipsd_b);
    }

    int
    findEntryCovering(int ipsd_a, int ipsd_b)
    {
        if (!isIPSDIndexValid(ipsd_a) || !isIPSDIndexValid(ipsd_b)) {
            return -1;
        }

        for (int i = 0; i < static_cast<int>(m_entries.size()); ++i) {
            if (covers(i, ipsd_a, ipsd_b)) {
                touch(i);
                return i;
            }
        }

        return -1;
    }

    int
    selectVictim() const
    {
        assert(!m_entries.empty());

        for (int i = 0; i < static_cast<int>(m_entries.size()); ++i) {
            if (!m_entries[i].valid) {
                return i;
            }
        }

        uint64_t least_touch = std::numeric_limits<uint64_t>::max();
        int victim = -1;
        for (int i = 0; i < static_cast<int>(m_entries.size()); ++i) {
            if (m_entries[i].last_touch < least_touch) {
                least_touch = m_entries[i].last_touch;
                victim = i;
            }
        }

        assert(victim >= 0);
        return victim;
    }

    void
    allocate(int index, int ipsd_a, int ipsd_b)
    {
        assert(isIndexValid(index));
        assert(isIPSDIndexValid(ipsd_a));
        assert(isIPSDIndexValid(ipsd_b));

        Entry& entry = m_entries[index];
        entry.valid = true;
        std::fill(entry.ipsd_group.begin(), entry.ipsd_group.end(), false);
        entry.ipsd_group[ipsd_a] = true;
        entry.ipsd_group[ipsd_b] = true;
        entry.sharers.clear();
        touch(index);
    }

    void
    addIPSD(int index, int ipsd_index)
    {
        assert(isValid(index));
        assert(isIPSDIndexValid(ipsd_index));
        m_entries[index].ipsd_group[ipsd_index] = true;
        touch(index);
    }

    void
    addSharer(int index, MachineID requestor)
    {
        assert(isValid(index));
        m_entries[index].sharers.add(requestor);
        touch(index);
    }

    void
    addSharers(int index, const NetDest& sharers)
    {
        assert(isValid(index));
        m_entries[index].sharers.addNetDest(sharers);
        touch(index);
    }

    NetDest
    getSharers(int index) const
    {
        assert(isValid(index));
        return m_entries[index].sharers;
    }

    NetDest
    filterSharers(int index, const NetDest& cgv_sharers) const
    {
        if (!isValid(index)) {
            return cgv_sharers;
        }
        return cgv_sharers.AND(m_entries[index].sharers);
    }

    void
    print(std::ostream& out) const
    {
        out << "CPSDTable(size=" << m_entries.size() << ")";
    }

  private:
    void
    touch(int index)
    {
        assert(isIndexValid(index));
        m_entries[index].last_touch = ++m_timestamp;
    }

    int m_l1_num;
    int m_pcs_num;
    int m_ipsd_entries;
    uint64_t m_timestamp;
    std::vector<Entry> m_entries;
};

inline std::ostream&
operator<<(std::ostream& out, const CPSDTable& obj)
{
    obj.print(out);
    out << std::flush;
    return out;
}

} // namespace ruby
} // namespace gem5

#endif // __MEM_RUBY_STRUCTURES_CPSDTABLE_HH__
