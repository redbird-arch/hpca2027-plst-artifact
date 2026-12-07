/*
 * IPSDTable is a small helper structure used by the PLST prototype.
 */

#ifndef __MEM_RUBY_STRUCTURES_IPSDTABLE_HH__
#define __MEM_RUBY_STRUCTURES_IPSDTABLE_HH__

#include <cassert>
#include <cstdint>
#include <limits>

#include "base/types.hh"
#include <iostream>
#include <vector>

#include "mem/ruby/common/MachineID.hh"
#include "mem/ruby/common/NetDest.hh"

namespace gem5
{

namespace ruby
{

class IPSDTable
{
  public:
    /*
     * Legacy mode uses fixed core groups. Opt-in ASID mode uses a root tag
     * and LRU replacement; the controller invalidates all old references
     * before calling allocateAddressSpace() on an occupied slot.
     */
    struct Entry
    {
        bool valid = false;
        NetDest sharers;
        Addr addressSpaceId = 0;
        uint64_t lastTouch = 0;
    };

    IPSDTable(int l1_num, int pcs_num, int asid_entries = 0,
              bool unbounded = false)
        : m_l1_num(l1_num), m_pcs_num(pcs_num), m_unbounded(unbounded)
    {
        assert(m_l1_num > 0);
        assert(m_pcs_num > 0);
        assert((m_l1_num % m_pcs_num) == 0);
        assert(asid_entries >= 0);
        m_entries.resize(asid_entries > 0 ? asid_entries : m_l1_num / m_pcs_num);
    }

    int size() const { return m_entries.size(); }

    bool
    isIndexValid(int index) const
    {
        return index >= 0 && index < static_cast<int>(m_entries.size());
    }

    bool
    isValid(int index) const
    {
        return isIndexValid(index) && m_entries[index].valid;
    }

    int findAddressSpace(Addr id) const
    {
        for (int i = 0; i < size(); ++i)
            if (m_entries[i].valid && m_entries[i].addressSpaceId == id)
                return i;
        return -1;
    }

    int selectVictim()
    {
        int victim = 0;
        uint64_t oldest = std::numeric_limits<uint64_t>::max();
        for (int i = 0; i < size(); ++i) {
            if (!m_entries[i].valid)
                return i;
            if (m_entries[i].lastTouch < oldest) {
                oldest = m_entries[i].lastTouch;
                victim = i;
            }
        }
        if (m_unbounded) {
            m_entries.emplace_back();
            return size() - 1;
        }
        return victim;
    }

    void allocateAddressSpace(int index, Addr id)
    {
        assert(isIndexValid(index));
        auto &entry = m_entries[index];
        entry.sharers.clear();
        entry.addressSpaceId = id;
        entry.lastTouch = ++m_timestamp;
        entry.valid = true;
    }

    void
    allocate(int index)
    {
        assert(isIndexValid(index));
        m_entries[index].valid = true;
    }

    void
    addSharer(int index, MachineID requestor)
    {
        assert(isIndexValid(index));
        m_entries[index].valid = true;
        m_entries[index].sharers.add(requestor);
        m_entries[index].lastTouch = ++m_timestamp;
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

        /*
         * IPSD is only a false-sharer filter.  It is always intersected with
         * the CGV directory sharers so a stale or overly broad IPSD entry
         * cannot add extra destinations.
         */
        return cgv_sharers.AND(m_entries[index].sharers);
    }

    void
    print(std::ostream& out) const
    {
        out << "IPSDTable(size=" << m_entries.size() << ")";
    }

  private:
    int m_l1_num;
    int m_pcs_num;
    bool m_unbounded;
    std::vector<Entry> m_entries;
    uint64_t m_timestamp = 0;
};

inline std::ostream&
operator<<(std::ostream& out, const IPSDTable& obj)
{
    obj.print(out);
    out << std::flush;
    return out;
}

} // namespace ruby
} // namespace gem5

#endif // __MEM_RUBY_STRUCTURES_IPSDTABLE_HH__
