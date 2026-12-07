# Copyright (c) 2006-2007 The Regents of The University of Michigan
# Copyright (c) 2009,2015 Advanced Micro Devices, Inc.
# Copyright (c) 2013 Mark D. Hill and David A. Wood
# Copyright (c) 2020 ARM Limited
# All rights reserved.
#
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the following conditions are
# met: redistributions of source code must retain the above copyright
# notice, this list of conditions and the following disclaimer;
# redistributions in binary form must reproduce the above copyright
# notice, this list of conditions and the following disclaimer in the
# documentation and/or other materials provided with the distribution;
# neither the name of the copyright holders nor the names of its
# contributors may be used to endorse or promote products derived from
# this software without specific prior written permission.
#
# THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS
# "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT
# LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR
# A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT
# OWNER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL,
# SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT
# LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE,
# DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY
# THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
# (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
# OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.

import math

from common import FileSystemConfig

import m5
from m5.defines import buildEnv
from m5.objects import *

from .Ruby import (
    create_directories,
    create_topology,
    send_evicts,
)


#
# Declare caches used by the protocol
#
class L0Cache(RubyCache):
    pass


class L1Cache(RubyCache):
    pass


class L2Cache(RubyCache):
    pass

#class SnoopFilter(RubySnoopFilter):
#    pass
class TriggerMessageBuffer(MessageBuffer):
    """
    MessageBuffer for triggering internal controller events.
    These buffers should not be affected by the Ruby tester randomization
    and allow poping messages enqueued in the same cycle.
    """

    randomization = "disabled"
    allow_zero_latency = True
    

def define_options(parser):
    parser.add_argument(
        "--num-clusters",
        type=int,
        default=1,
        help="number of clusters in a design in which there are shared\
            caches private to clusters",
    )
    parser.add_argument("--l0i_size", type=str, default="4096B")
    parser.add_argument("--l0d_size", type=str, default="4096B")
    parser.add_argument("--l0i_assoc", type=int, default=1)
    parser.add_argument("--l0d_assoc", type=int, default=1)
    parser.add_argument("--SF_size", type=str, default="1MB")
    parser.add_argument("--SF_assoc", type=int, default=8)
    parser.add_argument("--SF_expand", type=int, default=1)
    parser.add_argument("--l0_transitions_per_cycle", type=int, default=32)
    parser.add_argument("--l1_transitions_per_cycle", type=int, default=32)
    parser.add_argument("--l2_transitions_per_cycle", type=int, default=4)
    parser.add_argument("--num_pcs", type=int, default=1)
    parser.add_argument("--CPSD_num", "--cpsd-num", dest="CPSD_num",
                        type=int, default=16)
    parser.add_argument("--asid-ipsd", action="store_true", default=False,
                        help="x86 FS TimingSimpleCPU: CR3-tagged IPSD")
    parser.add_argument("--ipsd-entries", type=int, default=16)
    parser.add_argument("--ipsd-unbounded", action="store_true", default=False)
    parser.add_argument("--PST_en", type=int, default=0)
    #parser.add_argument("--PST_en", type=uint64_t, default=0)
    parser.add_argument("--CS_period", type=int, default=0) # 0 means not context switch
    parser.add_argument(
        "--enable-prefetch",
        action="store_true",
        default=False,
        help="Enable Ruby hardware prefetcher",
    )
    return


def create_system(
    options, full_system, system, dma_ports, bootmem, ruby_system, cpus
):
    if buildEnv["PROTOCOL"] != "MESI_Three_Level":
        fatal(
            "This script requires the MESI_Three_Level protocol to be\
               built."
        )

    cpu_sequencers = []

    #
    # The ruby network creation expects the list of nodes in the system to be
    # consistent with the NetDest list.  Therefore the l1 controller nodes
    # must be listed before the directory nodes and directory nodes before
    # dma nodes, etc.
    #
    l0_cntrl_nodes = []
    l1_cntrl_nodes = []
    l2_cntrl_nodes = []
    dma_cntrl_nodes = []
    print("l1 size:", options.l1d_size, " l1 assoc:", options.l1d_assoc)
    print("l2 size:", options.l2_size, " l2 assoc:", options.l2_assoc)
    print("SF size:", options.SF_size, " SF assoc:", options.SF_assoc)

    assert options.num_cpus % options.num_clusters == 0
    num_cpus_per_cluster = options.num_cpus // options.num_clusters

    assert options.num_l2caches % options.num_clusters == 0
    num_l2caches_per_cluster = options.num_l2caches // options.num_clusters

    l2_bits = int(math.log(num_l2caches_per_cluster, 2))
    block_size_bits = int(math.log(options.cacheline_size, 2))
    l2_index_start = block_size_bits + l2_bits

    rnv_num = 0 # set fake node number for simple run
    if options.sche_mode == "Xcluster":
        rnv_num = options.num_cpus * (options.cluster_size - 1)
    elif options.sche_mode == "Random":
        assert(options.num_cpus > 1)
        if options.cluster_size > 1:
            rnv_num = options.num_cpus
    elif options.sche_mode == "Conti":
        rnv_num = 0
    else:
        assert(False)
    print("RNV num: ", rnv_num)
    print("Cluster Size: ", options.cluster_size, "Context Switch period: ", options.CS_period)

    enable_pst = False
    pst_group = False
    is_WC_dir = False

    # TSF is an independent mode: existing PST/WC settings remain unchanged.
    enable_tsf = options.PST_en == 6
    if enable_tsf and options.SF_assoc * options.SF_expand < 2:
        raise ValueError("TSF requires at least two directory ways per set")
    start_addr_inv = 0x700000
    if options.num_cpus == 16:
        start_addr_inv = 0x1f00000
    l2_request_latency=20
    l2_response_latency=20
    to_l1_latency=20
    if options.CS_period > 0:
        assert(options.PST_en == 2)
    if options.PST_en == 1:
        enable_pst = False
    elif options.PST_en == 2:
        #PST
        enable_pst = True
    elif options.PST_en == 3:
        # CDR
        enable_pst = False
        l2_request_latency=24
        l2_response_latency=24
        to_l1_latency=24
    elif options.PST_en == 4:
        # WC-dir
        l2_request_latency=20
        l2_response_latency=20
        to_l1_latency=20
        enable_pst = False
        is_WC_dir = True
    elif options.PST_en == 5:
        #PST group
        enable_pst = True
        pst_group = True
    asid_ipsd = getattr(options, "asid_ipsd", False)
    ipsd_entries = getattr(options, "ipsd_entries", 16)
    if asid_ipsd:
        from m5.objects import BaseTimingSimpleCPU
        if not full_system or not buildEnv.get("USE_X86_ISA", False):
            raise ValueError("--asid-ipsd requires x86 FS")
        if not pst_group or not enable_pst or options.cluster_size <= 1:
            raise ValueError("--asid-ipsd requires --PST_en=5 and cluster_size>1")
        if ipsd_entries <= 0:
            raise ValueError("--ipsd-entries must be positive")
        for cpu in cpus:
            if not isinstance(cpu, BaseTimingSimpleCPU):
                raise ValueError("--asid-ipsd currently requires TimingSimpleCPU")
            cpu.capture_address_space_id = True
    print("PST en ", enable_pst, " WC_dir ", is_WC_dir)

    # The requested TSF model uses exact pointers through four sharers and
    # the existing CGV above four; every shared line reserves one extra way.
    if enable_tsf:
        print("TSF enabled: precise <= 4, two entries and +1 cycle from 2 sharers")

    #
    # Must create the individual controllers before the network to ensure the
    # controller constructors are called before the network constructor
    #
    for i in range(options.num_clusters):
        for j in range(num_cpus_per_cluster):
            #
            # First create the Ruby objects associated with this cpu
            #
            l0i_cache = L0Cache(
                size=options.l0i_size,
                assoc=options.l0i_assoc,
                is_icache=True,
                start_index_bit=block_size_bits,
                replacement_policy=LRURP(),
                new_replacement_policy=0,
            )
            # print(l0i_cache.size, l0i_cache.assoc, l0i_cache.replacement_policy
            #     , l0i_cache.start_index_bit, l0i_cache.is_icache, l0i_cache.block_size
            #     , l0i_cache.dataArrayBanks, l0i_cache.tagArrayBanks, l0i_cache.dataAccessLatency
            #     , l0i_cache.tagAccessLatency, l0i_cache.resourceStalls, l0i_cache.ruby_system)

            l0d_cache = L0Cache(
                size=options.l0d_size,
                assoc=options.l0d_assoc,
                is_icache=False,
                start_index_bit=block_size_bits,
                #replacement_policy=LRURP(),
                new_replacement_policy=0,
            )

            clk_domain = cpus[i].clk_domain

            # Ruby prefetcher
            prefetcher = RubyPrefetcher(
                num_streams=16,
                unit_filter=256,
                nonunit_filter=256,
                train_misses=5,
                num_startup_pfs=4,
                cross_page=True,
            )

            l0_cntrl = L0Cache_Controller(
                version=i * num_cpus_per_cluster + j,
                Icache=l0i_cache,
                Dcache=l0d_cache,
                transitions_per_cycle=options.l0_transitions_per_cycle,
                prefetcher=prefetcher,
                enable_prefetch=options.enable_prefetch,
                send_evictions=send_evicts(options),
                debugAddr=0xfffff,
                clk_domain=clk_domain,
                ruby_system=ruby_system,
            )

            cpu_seq = RubySequencer(
                version=i * num_cpus_per_cluster + j,
                clk_domain=clk_domain,
                deadlock_threshold=5000000,
                dcache=l0d_cache,
                ruby_system=ruby_system,
            )

            l0_cntrl.sequencer = cpu_seq

            l1_cache = L1Cache(
                size=options.l1d_size,
                assoc=options.l1d_assoc,
                start_index_bit=block_size_bits,
                is_icache=False,
                new_replacement_policy=0,
            )

            l1_cntrl = L1Cache_Controller(

                # Notify TSF about clean evictions without changing other modes.
                TSF_en=enable_tsf,
                version=i * num_cpus_per_cluster + j,
                cache=l1_cache,
                l2_select_num_bits=l2_bits,
                l1_request_latency=7,
                l1_response_latency=7,
                to_l2_latency=7,
                number_of_TBEs=64,
                debugAddr=0xfffff,
                start_addr_inv=start_addr_inv,
                addr_inv=0,
                cluster_id=i,
                transitions_per_cycle=options.l1_transitions_per_cycle,
                ruby_system=ruby_system,
            )

            exec(
                "ruby_system.l0_cntrl%d = l0_cntrl"
                % (i * num_cpus_per_cluster + j)
            )
            exec(
                "ruby_system.l1_cntrl%d = l1_cntrl"
                % (i * num_cpus_per_cluster + j)
            )

            #
            # Add controllers and sequencers to the appropriate lists
            #
            cpu_sequencers.append(cpu_seq)
            l0_cntrl_nodes.append(l0_cntrl)
            l1_cntrl_nodes.append(l1_cntrl)

            # Connect the L0 and L1 controllers
            l0_cntrl.prefetchQueue = MessageBuffer()
            l0_cntrl.mandatoryQueue = MessageBuffer()
            l0_cntrl.bufferToL1 = MessageBuffer(ordered=False)
            l1_cntrl.bufferFromL0 = l0_cntrl.bufferToL1
            l0_cntrl.bufferFromL1 = MessageBuffer(ordered=False)
            l1_cntrl.bufferToL0 = l0_cntrl.bufferFromL1

            # Connect the L1 controllers and the network
            l1_cntrl.requestToL2 = MessageBuffer()

            # TSF preserves each source's clean-eviction/acquisition ordering.
            if enable_tsf:
                l1_cntrl.requestToL2.ordered = True
            l1_cntrl.requestToL2.out_port = ruby_system.network.in_port
            l1_cntrl.responseToL2 = MessageBuffer()
            l1_cntrl.responseToL2.out_port = ruby_system.network.in_port
            l1_cntrl.unblockToL2 = MessageBuffer()
            l1_cntrl.unblockToL2.out_port = ruby_system.network.in_port

            #l1_cntrl.requestFromL2 = MessageBuffer(buffer_size=2, max_dequeue_rate=1)
            l1_cntrl.requestFromL2 = MessageBuffer()
            l1_cntrl.requestFromL2.in_port = ruby_system.network.out_port
            l1_cntrl.responseFromL2 = MessageBuffer()
            l1_cntrl.responseFromL2.in_port = ruby_system.network.out_port

            l1_cntrl.TriggerPort = MessageBuffer(max_dequeue_rate=1)

        for j in range(rnv_num):
            #
            # Create the RNV node
            #
            l1_cache = L1Cache(
                size=options.l1d_size,
                assoc=options.l1d_assoc,
                start_index_bit=block_size_bits,
                is_icache=False,
            )

            l1_cntrl = L1Cache_Controller(

                # Notify TSF about clean evictions without changing other modes.
                TSF_en=enable_tsf,
                version=options.num_clusters * num_cpus_per_cluster + i * rnv_num + j,
                cache=l1_cache,
                l2_select_num_bits=l2_bits,
                l1_request_latency=7,
                l1_response_latency=7,
                #l1_response_latency_ack=7,
                to_l2_latency=7,
                inter_latency=7,
                number_of_TBEs=6,
                debugAddr=0xfffff,
                start_addr_inv=start_addr_inv,
                addr_inv=0,
                cluster_id=i,
                transitions_per_cycle=options.l1_transitions_per_cycle,
                ruby_system=ruby_system,
            )

            exec(
                "ruby_system.l1_cntrl%d = l1_cntrl"
                % (options.num_clusters * num_cpus_per_cluster + i * rnv_num + j)
            )

            #
            # Add controllers and sequencers to the appropriate lists
            #
            l1_cntrl_nodes.append(l1_cntrl)

            # Connect RNV controllers
            l1_cntrl.bufferFromL0 = MessageBuffer(ordered=False)
            l1_cntrl.bufferToL0 = MessageBuffer(ordered=False)

            # Connect the L1 controllers and the network
            l1_cntrl.requestToL2 = MessageBuffer()

            # TSF preserves each source's clean-eviction/acquisition ordering.
            if enable_tsf:
                l1_cntrl.requestToL2.ordered = True
            l1_cntrl.requestToL2.out_port = ruby_system.network.in_port
            l1_cntrl.responseToL2 = MessageBuffer(max_dequeue_rate=1)
            l1_cntrl.responseToL2.out_port = ruby_system.network.in_port
            l1_cntrl.unblockToL2 = MessageBuffer()
            l1_cntrl.unblockToL2.out_port = ruby_system.network.in_port

            l1_cntrl.requestFromL2 = MessageBuffer(buffer_size=2, max_dequeue_rate=1)
            l1_cntrl.requestFromL2.in_port = ruby_system.network.out_port
            l1_cntrl.responseFromL2 = MessageBuffer()
            l1_cntrl.responseFromL2.in_port = ruby_system.network.out_port

            l1_cntrl.TriggerPort = MessageBuffer(max_dequeue_rate=1)

        for j in range(num_l2caches_per_cluster):
            l2_cache = L2Cache(
                size=options.l2_size,
                assoc=options.l2_assoc,
                start_index_bit=l2_index_start,
                new_replacement_policy=1,
                context_switch_period=options.CS_period,
            )

            SF = L2Cache(
                size=options.SF_size,
                assoc=options.SF_assoc,
                expand=options.SF_expand,

                # Only the snoop filter reserves TSF companion ways.
                tsf_enabled=enable_tsf,
                start_index_bit=l2_index_start,
                new_replacement_policy=1,
            )

            l2_cntrl = L2Cache_Controller(
                version=i * num_l2caches_per_cluster + j,
                L2cache=l2_cache,
                SF=SF, 
                l2_request_latency=l2_request_latency,
                l2_response_latency=l2_response_latency,
                to_l1_latency=to_l1_latency,
                cluster_size=options.cluster_size,
                number_of_TBEs=128,
                rnv_num=rnv_num,
                l1_num=options.num_cpus,
                Pcs_num=options.num_pcs,
                CPSD_num=options.CPSD_num,
                PST_en=enable_pst,
                PST_group=pst_group,
                is_WC_dir=is_WC_dir,

                # TSF never enables the existing PST or WC approximation.
                TSF_en=enable_tsf,
                cluster_id=i,
                debugAddr=0xfffff,
                transitions_per_cycle=options.l2_transitions_per_cycle,
                ruby_system=ruby_system,
            )
            if asid_ipsd:
                l2_cntrl.IPSD_use_asid = True
                l2_cntrl.IPSD_num = ipsd_entries
                l2_cntrl.IPSD_unbounded = options.ipsd_unbounded

            exec(
                "ruby_system.l2_cntrl%d = l2_cntrl"
                % (i * num_l2caches_per_cluster + j)
            )
            l2_cntrl_nodes.append(l2_cntrl)

            # Connect the L2 controllers and the network
            l2_cntrl.DirRequestFromL2Cache = MessageBuffer()
            l2_cntrl.DirRequestFromL2Cache.out_port = (
                ruby_system.network.in_port
            )
            l2_cntrl.L1RequestFromL2Cache = MessageBuffer()
            #l2_cntrl.L1RequestFromL2Cache = MessageBuffer()
            l2_cntrl.L1RequestFromL2Cache.out_port = (
                ruby_system.network.in_port
            )
            l2_cntrl.responseFromL2Cache = MessageBuffer(max_dequeue_rate=1)
            #l2_cntrl.responseFromL2Cache = MessageBuffer()
            l2_cntrl.responseFromL2Cache.out_port = ruby_system.network.in_port

            l2_cntrl.unblockToL2Cache = MessageBuffer(buffer_size=2,max_dequeue_rate=1)
            #l2_cntrl.unblockToL2Cache = MessageBuffer()
            l2_cntrl.unblockToL2Cache.in_port = ruby_system.network.out_port
            l2_cntrl.L1RequestToL2Cache = MessageBuffer(max_dequeue_rate=1)
            #l2_cntrl.L1RequestToL2Cache = MessageBuffer()
            l2_cntrl.L1RequestToL2Cache.in_port = ruby_system.network.out_port
            l2_cntrl.responseToL2Cache = MessageBuffer(max_dequeue_rate=1)
            #l2_cntrl.responseToL2Cache = MessageBuffer()
            l2_cntrl.responseToL2Cache.in_port = ruby_system.network.out_port

            l2_cntrl.TriggerPort = TriggerMessageBuffer()

    # Run each of the ruby memory controllers at a ratio of the frequency of
    # the ruby system
    # clk_divider value is a fix to pass regression.
    ruby_system.memctrl_clk_domain = DerivedClockDomain(
        clk_domain=ruby_system.clk_domain, clk_divider=3
    )

    mem_dir_cntrl_nodes, rom_dir_cntrl_node = create_directories(
        options, bootmem, ruby_system, system
    )
    dir_cntrl_nodes = mem_dir_cntrl_nodes[:]
    if rom_dir_cntrl_node is not None:
        dir_cntrl_nodes.append(rom_dir_cntrl_node)
    for dir_cntrl in dir_cntrl_nodes:
        # Connect the directory controllers and the network
        dir_cntrl.requestToDir = MessageBuffer()
        dir_cntrl.requestToDir.in_port = ruby_system.network.out_port
        dir_cntrl.responseToDir = MessageBuffer()
        dir_cntrl.responseToDir.in_port = ruby_system.network.out_port
        dir_cntrl.responseFromDir = MessageBuffer()
        dir_cntrl.responseFromDir.out_port = ruby_system.network.in_port
        dir_cntrl.requestToMemory = MessageBuffer()
        dir_cntrl.responseFromMemory = MessageBuffer()
        dir_cntrl.debugAddr=0x1ff380

    for i, dma_port in enumerate(dma_ports):
        #
        # Create the Ruby objects associated with the dma controller
        #
        dma_seq = DMASequencer(version=i, ruby_system=ruby_system)

        dma_cntrl = DMA_Controller(
            version=i,
            dma_sequencer=dma_seq,
            transitions_per_cycle=options.ports,
            ruby_system=ruby_system,
        )

        exec("ruby_system.dma_cntrl%d = dma_cntrl" % i)
        exec("ruby_system.dma_cntrl%d.dma_sequencer.in_ports = dma_port" % i)
        dma_cntrl_nodes.append(dma_cntrl)

        # Connect the dma controller to the network
        dma_cntrl.mandatoryQueue = MessageBuffer()
        dma_cntrl.responseFromDir = MessageBuffer(ordered=False)
        dma_cntrl.responseFromDir.in_port = ruby_system.network.out_port
        dma_cntrl.requestToDir = MessageBuffer()
        dma_cntrl.requestToDir.out_port = ruby_system.network.in_port

    all_cntrls = (
        l0_cntrl_nodes
        + l1_cntrl_nodes
        + l2_cntrl_nodes
        + dir_cntrl_nodes
        + dma_cntrl_nodes
    )

    # Create the io controller and the sequencer
    if full_system:
        io_seq = DMASequencer(version=len(dma_ports), ruby_system=ruby_system)
        ruby_system._io_port = io_seq
        io_controller = DMA_Controller(
            version=len(dma_ports),
            dma_sequencer=io_seq,
            ruby_system=ruby_system,
        )
        ruby_system.io_controller = io_controller

        # Connect the dma controller to the network
        io_controller.mandatoryQueue = MessageBuffer()
        io_controller.responseFromDir = MessageBuffer(ordered=False)
        io_controller.responseFromDir.in_port = ruby_system.network.out_port
        io_controller.requestToDir = MessageBuffer()
        io_controller.requestToDir.out_port = ruby_system.network.in_port

        all_cntrls = all_cntrls + [io_controller]
    # Register configuration with filesystem
    else:
        for i in range(options.num_clusters):
            for j in range(num_cpus_per_cluster):
                FileSystemConfig.register_cpu(
                    physical_package_id=0,
                    core_siblings=range(options.num_cpus),
                    core_id=i * num_cpus_per_cluster + j,
                    thread_siblings=[],
                )

                FileSystemConfig.register_cache(
                    level=0,
                    idu_type="Instruction",
                    size=options.l0i_size,
                    line_size=options.cacheline_size,
                    assoc=1,
                    cpus=[i * num_cpus_per_cluster + j],
                )
                FileSystemConfig.register_cache(
                    level=0,
                    idu_type="Data",
                    size=options.l0d_size,
                    line_size=options.cacheline_size,
                    assoc=1,
                    cpus=[i * num_cpus_per_cluster + j],
                )

                FileSystemConfig.register_cache(
                    level=1,
                    idu_type="Unified",
                    size=options.l1d_size,
                    line_size=options.cacheline_size,
                    assoc=options.l1d_assoc,
                    cpus=[i * num_cpus_per_cluster + j],
                )

            FileSystemConfig.register_cache(
                level=2,
                idu_type="Unified",
                size=str(
                    MemorySize(options.l2_size) * num_l2caches_per_cluster
                )
                + "B",
                line_size=options.cacheline_size,
                assoc=options.l2_assoc,
                cpus=[
                    n
                    for n in range(
                        i * num_cpus_per_cluster,
                        (i + 1) * num_cpus_per_cluster,
                    )
                ],
            )

    ruby_system.network.number_of_virtual_networks = 3
    topology = create_topology(all_cntrls, options)
    return (cpu_sequencers, mem_dir_cntrl_nodes, topology)
