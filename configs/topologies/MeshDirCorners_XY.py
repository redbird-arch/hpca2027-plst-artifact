# Copyright (c) 2010 Advanced Micro Devices, Inc.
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

from common import FileSystemConfig
from topologies.BaseTopology import SimpleTopology

from m5.objects import *
from m5.params import *

# Creates a Mesh topology with 4 directories, one at each corner.
# One L1 (and L2, depending on the protocol) are connected to each router.
# XY routing is enforced (using link weights) to guarantee deadlock freedom.


class MeshDirCorners_XY(SimpleTopology):
    description = "MeshDirCorners_XY"

    def __init__(self, controllers):
        self.nodes = controllers

    def makeTopology(self, options, network, IntLink, ExtLink, Router):
        nodes = self.nodes

        rnv_num = 0 # set fake node number for simple run
        if options.sche_mode == "Xcluster":
            rnv_num = options.num_cpus * (options.cluster_size - 1)
        elif options.sche_mode == "Random":
            if options.cluster_size > 1:
                rnv_num = options.num_cpus
        elif options.sche_mode == "Conti":
            rnv_num = 0
        else:
            assert(False)
        print("RNV num:   ", rnv_num)
        assert(options.num_l2caches < 16)

        if options.num_cpus > 1:
            num_routers = 256 # constant
            num_rows = 16 # constant
        else:
            num_routers = 8 # constant
            num_rows = 4 # constant
        row_range= 0
        col_range= 0
        sche_mode_list = ["Conti","Random","Xcluster"]
        cpu_num_list   = [4,16,64,128]
        router_id_list = [[[] for i in range(len(cpu_num_list))] for i in range(len(sche_mode_list))]
        l2_pos = [[[] for i in range(len(cpu_num_list))] for i in range(len(sche_mode_list))]
        router_id_list[0][0] = [0,1,16,17] # Conti_4
        l2_pos[0][0]      = [0,1,16,17]
        router_id_list[0][1] = [0,2,32,34,1,3,33,35,16,18,48,50,17,19,49,51] # Conti_16
        l2_pos[0][1]      = [0,2,33,35]
        router_id_list[0][2] = [0,2,4,6,8,10,12,14,32,34,36,38,40,42,44,46,1,3,5,7,9,11,13,15,33,35,37,39,41,43,45,47,
                               16,18,20,22,24,26,28,30,48,50,52,54,56,58,60,62,17,19,21,23,25,27,29,31,49,51,53,55,57,59,61,63] # Conti_64
        l2_pos[0][2]      = [0,2,17,19,44,46,61,63]
        router_id_list[0][3] = [0,2,4,6,8,10,12,14,32,34,36,38,40,42,44,46,64,66,68,70,72,74,76,78,96,98,100,102,104,106,108,110,
                                1,3,5,7,9,11,13,15,33,35,37,39,41,43,45,47,65,67,69,71,73,75,77,79,97,99,101,103,105,107,109,111,
                                16,18,20,22,24,26,28,30,48,50,52,54,56,58,60,62,80,82,84,86,88,90,92,94,112,114,116,118,120,122,124,126,
                                17,19,21,23,25,27,29,31,49,51,53,55,57,59,61,63,81,83,85,87,89,91,93,95,113,115,117,119,121,123,125,127] # Conti_128
        l2_pos[0][3]      = [0,8,39,45,64,72,103,111]
        # if options.cluster_size < 5:
        router_id_list[1][0] = [0,2,1,3,16,18,17,19] # Random_4
        l2_pos[1][0]      = [0,1,16,17]
        router_id_list[1][1] = [0,2,4,6,32,34,36,37,1,3,5,7,33,35,37,39,16,18,20,22,48,50,52,54,17,19,21,23,49,51,53,55] # Random_16
        l2_pos[1][1]      = [0,4,37,39]
        router_id_list[1][2] = [0,2,4,6,8,10,12,14,32,34,36,38,40,42,44,46,64,66,68,70,72,74,76,78,96,98,100,102,104,106,108,110,
                                1,3,5,7,9,11,13,15,33,35,37,39,41,43,45,47,65,67,69,71,73,75,77,79,97,99,101,103,105,107,109,111,
                                16,18,20,22,24,26,28,30,48,50,52,54,56,58,60,62,80,82,84,86,88,90,92,94,112,114,116,118,120,122,124,126,
                                17,19,21,23,25,27,29,31,49,51,53,55,57,59,61,63,81,83,85,87,89,91,93,95,113,115,117,119,121,123,125,127] # Random_64
        l2_pos[1][2]      = [0,8,39,47,64,72,103,111]
        router_id_list[1][3] = [0,2,4,6,8,10,12,14,32,34,36,38,40,42,44,46,64,66,68,70,72,74,76,78,96,98,100,102,104,106,108,110,128,130,132,134,136,138,140,142,160,162,164,166,168,170,172,174,192,194,196,198,200,202,204,206,224,226,228,230,232,234,236,238,
                                1,3,5,7,9,11,13,15,33,35,37,39,41,43,45,47,65,67,69,71,73,75,77,79,97,99,101,103,105,107,109,111,129,131,133,135,137,139,141,143,161,163,165,167,169,171,173,175,193,195,197,199,201,203,205,207,225,227,229,231,233,235,237,239,
                                16,18,20,22,24,26,28,30,48,50,52,54,56,58,60,62,80,82,84,86,88,90,92,94,112,114,116,118,120,122,124,126,144,146,148,150,152,154,156,158,176,178,180,182,184,186,188,190,208,210,212,214,216,218,220,222,240,242,244,246,248,250,252,254,
                                17,19,21,23,25,27,29,31,49,51,53,55,57,59,61,63,81,83,85,87,89,91,93,95,113,115,117,119,121,123,125,127,145,147,149,151,153,155,157,159,177,179,181,183,185,187,189,191,209,211,213,215,217,219,221,223,241,243,245,247,249,251,253,255] # Random_128
        l2_pos[1][3]      = [0,8,64,72,128,136,192,200]
        # else:
        #     assert(False)
        router_id_list[2][0] = [0,2,4,6,1,3,5,7,16,18,20,22,17,19,21,23] # Xcluster_4
        l2_pos[2][0]      = [0,1,16,17]
        router_id_list[2][1] = [0,2,4,6,8,10,12,14,32,34,36,38,40,42,44,46,1,3,5,7,9,11,13,15,33,35,37,39,41,43,45,47,
                                16,18,20,22,24,26,28,30,48,50,52,54,56,58,60,62,17,19,21,23,25,27,29,31,49,51,53,55,57,59,61,63] # Xcluster_16
        l2_pos[2][1]      = [0,4,37,39]
        router_id_list[2][2] = [0,2,4,6,8,10,12,14,32,34,36,38,40,42,44,46,64,66,68,70,72,74,76,78,96,98,100,102,104,106,108,110,128,130,132,134,136,138,140,142,160,162,164,166,168,170,172,174,192,194,196,198,200,202,204,206,224,226,228,230,232,234,236,238,
                                1,3,5,7,9,11,13,15,33,35,37,39,41,43,45,47,65,67,69,71,73,75,77,79,97,99,101,103,105,107,109,111,129,131,133,135,137,139,141,143,161,163,165,167,169,171,173,175,193,195,197,199,201,203,205,207,225,227,229,231,233,235,237,239,
                                16,18,20,22,24,26,28,30,48,50,52,54,56,58,60,62,80,82,84,86,88,90,92,94,112,114,116,118,120,122,124,126,144,146,148,150,152,154,156,158,176,178,180,182,184,186,188,190,208,210,212,214,216,218,220,222,240,242,244,246,248,250,252,254,
                                17,19,21,23,25,27,29,31,49,51,53,55,57,59,61,63,81,83,85,87,89,91,93,95,113,115,117,119,121,123,125,127,145,147,149,151,153,155,157,159,177,179,181,183,185,187,189,191,209,211,213,215,217,219,221,223,241,243,245,247,249,251,253,255] # Xcluster_64
        l2_pos[2][2]      = [0,8,39,47,64,72,103,111]
        router_id_list[2][3] = [0,2,4,6,8,10,12,14,32,34,36,38,40,42,44,46,64,66,68,70,72,74,76,78,96,98,100,102,104,106,108,110,128,130,132,134,136,138,140,142,160,162,164,166,168,170,172,174,192,194,196,198,200,202,204,206,224,226,228,230,232,234,236,238,
                                0,2,4,6,8,10,12,14,32,34,36,38,40,42,44,46,64,66,68,70,72,74,76,78,96,98,100,102,104,106,108,110,128,130,132,134,136,138,140,142,160,162,164,166,168,170,172,174,192,194,196,198,200,202,204,206,224,226,228,230,232,234,236,238,
                                1,3,5,7,9,11,13,15,33,35,37,39,41,43,45,47,65,67,69,71,73,75,77,79,97,99,101,103,105,107,109,111,129,131,133,135,137,139,141,143,161,163,165,167,169,171,173,175,193,195,197,199,201,203,205,207,225,227,229,231,233,235,237,239,
                                1,3,5,7,9,11,13,15,33,35,37,39,41,43,45,47,65,67,69,71,73,75,77,79,97,99,101,103,105,107,109,111,129,131,133,135,137,139,141,143,161,163,165,167,169,171,173,175,193,195,197,199,201,203,205,207,225,227,229,231,233,235,237,239,
                                16,18,20,22,24,26,28,30,48,50,52,54,56,58,60,62,80,82,84,86,88,90,92,94,112,114,116,118,120,122,124,126,144,146,148,150,152,154,156,158,176,178,180,182,184,186,188,190,208,210,212,214,216,218,220,222,240,242,244,246,248,250,252,254,
                                16,18,20,22,24,26,28,30,48,50,52,54,56,58,60,62,80,82,84,86,88,90,92,94,112,114,116,118,120,122,124,126,144,146,148,150,152,154,156,158,176,178,180,182,184,186,188,190,208,210,212,214,216,218,220,222,240,242,244,246,248,250,252,254,
                                17,19,21,23,25,27,29,31,49,51,53,55,57,59,61,63,81,83,85,87,89,91,93,95,113,115,117,119,121,123,125,127,145,147,149,151,153,155,157,159,177,179,181,183,185,187,189,191,209,211,213,215,217,219,221,223,241,243,245,247,249,251,253,255,
                                17,19,21,23,25,27,29,31,49,51,53,55,57,59,61,63,81,83,85,87,89,91,93,95,113,115,117,119,121,123,125,127,145,147,149,151,153,155,157,159,177,179,181,183,185,187,189,191,209,211,213,215,217,219,221,223,241,243,245,247,249,251,253,255] # Xcluster_128
        l2_pos[2][3]      = [0,8,64,72,128,136,192,200]

        # default values for link latency and router latency.
        # Can be over-ridden on a per link/router basis
        link_latency = options.link_latency  # used by simple and garnet
        router_latency = options.router_latency  # only used by garnet

        # First determine which nodes are cache cntrls vs. dirs vs. dma
        cache_nodes = []
        dir_nodes = []
        dma_nodes = []
        for node in nodes:
            print(node)
            if (
                node.type == "L0Cache_Controller"
                or node.type == "L1Cache_Controller"
                or node.type == "L2Cache_Controller"
            ):
                cache_nodes.append(node)
            elif node.type == "Directory_Controller":
                dir_nodes.append(node)
            elif node.type == "DMA_Controller":
                dma_nodes.append(node)

        # Obviously the number or rows must be <= the number of routers
        # and evenly divisible.  Also the number of caches must be a
        # multiple of the number of routers and the number of directories
        # must be four.
        assert num_rows > 0 and num_rows <= num_routers
        num_columns = int(num_routers / num_rows)
        assert num_columns * num_rows == num_routers
        #caches_per_router, remainder = divmod(len(cache_nodes), num_routers)
        #assert remainder == 0
        assert len(dir_nodes) == 4

        # Create the routers in the mesh
        routers = [
            Router(router_id=i, latency=router_latency)
            for i in range(num_routers)
        ]
        network.routers = routers

        # link counter to set unique link ids
        link_count = 0

        # Connect each cache controller to the appropriate router
        # Connect each cache controller to the appropriate router
        ext_links = []
        for i, n in enumerate(cache_nodes):
            link_latency = options.link_latency

            if n.type == "L0Cache_Controller":
                node_id = i
                assert(node_id < num_routers)
                assert(node_id >= 0)
                if options.num_cpus > 1:
                    router_id = router_id_list[sche_mode_list.index(options.sche_mode)][cpu_num_list.index(options.num_cpus)][node_id]
                else:
                    router_id = node_id

            elif n.type == "L1Cache_Controller":
                node_id = i - options.num_cpus
                if options.num_cpus > 1:
                    assert(node_id < len(router_id_list[sche_mode_list.index(options.sche_mode)][cpu_num_list.index(options.num_cpus)]))
                assert(node_id >= 0)
                if options.num_cpus > 1:
                    router_id = router_id_list[sche_mode_list.index(options.sche_mode)][cpu_num_list.index(options.num_cpus)][node_id]
                else:
                    router_id = node_id
            
            elif n.type == "L2Cache_Controller":
                node_id = i - options.num_cpus * 2 - rnv_num
                assert(node_id < num_routers)
                assert(node_id >= 0)
                if options.num_cpus > 1:
                    router_id = router_id_list[sche_mode_list.index(options.sche_mode)][cpu_num_list.index(options.num_cpus)][node_id]
                else:
                    router_id = node_id

            print(router_id, n, link_latency)
            assert(router_id < num_routers)
            ext_links.append(
                ExtLink(
                    link_id=link_count,
                    ext_node=n,
                    int_node=routers[router_id],
                    latency=link_latency,
                )
            )
            link_count += 1

        # NUMA Node for each quadrant
        # With odd columns or rows, the nodes will be unequal
        '''
        numa_nodes = [[], [], [], []]
        for i in range(num_routers):
            if i % num_columns < num_columns / 2 and i < num_routers / 2:
                numa_nodes[0].append(i)
            elif i % num_columns >= num_columns / 2 and i < num_routers / 2:
                numa_nodes[1].append(i)
            elif i % num_columns < num_columns / 2 and i >= num_routers / 2:
                numa_nodes[2].append(i)
            else:
                numa_nodes[3].append(i)

        num_numa_nodes = 0
        for n in numa_nodes:
            if n:
                num_numa_nodes += 1
                '''

        # Connect the dir nodes to the corners.
        ext_links.append(
            ExtLink(
                link_id=link_count,
                ext_node=dir_nodes[0],
                int_node=routers[0],
                latency=link_latency,
            )
        )
        link_count += 1
        ext_links.append(
            ExtLink(
                link_id=link_count,
                ext_node=dir_nodes[1],
                int_node=routers[num_columns - 1],
                latency=link_latency,
            )
        )
        link_count += 1
        ext_links.append(
            ExtLink(
                link_id=link_count,
                ext_node=dir_nodes[2],
                int_node=routers[num_routers - num_columns],
                latency=link_latency,
            )
        )
        link_count += 1
        ext_links.append(
            ExtLink(
                link_id=link_count,
                ext_node=dir_nodes[3],
                int_node=routers[num_routers - 1],
                latency=link_latency,
            )
        )
        link_count += 1

        # Connect the dma nodes to router 0.  These should only be DMA nodes.
        for i, node in enumerate(dma_nodes):
            assert node.type == "DMA_Controller"
            ext_links.append(
                ExtLink(
                    link_id=link_count,
                    ext_node=node,
                    int_node=routers[0],
                    latency=link_latency,
                )
            )

        network.ext_links = ext_links

        # Create the mesh links.
        int_links = []

        # East output to West input links (weight = 1)
        for row in range(num_rows):
            for col in range(num_columns):
                if col + 1 < num_columns:
                    east_out = col + (row * num_columns)
                    west_in = (col + 1) + (row * num_columns)
                    int_links.append(
                        IntLink(
                            link_id=link_count,
                            src_node=routers[east_out],
                            dst_node=routers[west_in],
                            src_outport="East",
                            dst_inport="West",
                            latency=link_latency,
                            weight=1,
                        )
                    )
                    link_count += 1

        # West output to East input links (weight = 1)
        for row in range(num_rows):
            for col in range(num_columns):
                if col + 1 < num_columns:
                    east_in = col + (row * num_columns)
                    west_out = (col + 1) + (row * num_columns)
                    int_links.append(
                        IntLink(
                            link_id=link_count,
                            src_node=routers[west_out],
                            dst_node=routers[east_in],
                            src_outport="West",
                            dst_inport="East",
                            latency=link_latency,
                            weight=1,
                        )
                    )
                    link_count += 1

        # North output to South input links (weight = 2)
        for col in range(num_columns):
            for row in range(num_rows):
                if row + 1 < num_rows:
                    north_out = col + (row * num_columns)
                    south_in = col + ((row + 1) * num_columns)
                    int_links.append(
                        IntLink(
                            link_id=link_count,
                            src_node=routers[north_out],
                            dst_node=routers[south_in],
                            src_outport="North",
                            dst_inport="South",
                            latency=link_latency,
                            weight=2,
                        )
                    )
                    link_count += 1

        # South output to North input links (weight = 2)
        for col in range(num_columns):
            for row in range(num_rows):
                if row + 1 < num_rows:
                    north_in = col + (row * num_columns)
                    south_out = col + ((row + 1) * num_columns)
                    int_links.append(
                        IntLink(
                            link_id=link_count,
                            src_node=routers[south_out],
                            dst_node=routers[north_in],
                            src_outport="South",
                            dst_inport="North",
                            latency=link_latency,
                            weight=2,
                        )
                    )
                    link_count += 1

        network.int_links = int_links

    # Register nodes with filesystem
    def registerTopology(self, options):
        i = 0
        if options.num_cpus > 1:
            num_routers = options.num_cpus
            num_rows = options.mesh_rows
            num_columns = int(num_routers / num_rows)
        else:
            num_routers = 8
            num_rows = 2
            num_columns = 4
        assert num_columns * num_rows == num_routers
        numa_nodes = [[], [], [], []]
        for i in range(num_routers):
            if i % num_columns < num_columns / 2 and i < num_routers / 2:
                numa_nodes[0].append(i)
            elif i % num_columns >= num_columns / 2 and i < num_routers / 2:
                numa_nodes[1].append(i)
            elif i % num_columns < num_columns / 2 and i >= num_routers / 2:
                numa_nodes[2].append(i)
            else:
                numa_nodes[3].append(i)
        print(numa_nodes)

        num_numa_nodes = 0
        for n in numa_nodes:
            if n:
                num_numa_nodes += 1

        for n in numa_nodes:
            if n:
                FileSystemConfig.register_node(
                    n, MemorySize(options.mem_size) // num_numa_nodes, i
                )
            i += 1
