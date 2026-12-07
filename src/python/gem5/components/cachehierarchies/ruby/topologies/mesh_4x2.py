# Copyright (c) 2021 The Regents of the University of California.
# All Rights Reserved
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

from m5.objects import (
    GarnetExtLink,
    GarnetIntLink,
    GarnetNetwork,
    GarnetRouter,
    GarnetNetworkInterface,
)


class Mesh4X2(GarnetNetwork):
    """A simple 4 x 2 mesh network."""

    def __init__(self, ruby_system):
        super().__init__()
        self.netifs = []
        self.ext_links = []
        self.int_links = []

        # TODO: These should be in a base class
        # https://gem5.atlassian.net/browse/GEM5-1039
        self.ruby_system = ruby_system

    def connectControllers(self, controllers, core_num, l3_num):
        """Connect all of the controllers to routers and connec the routers
        together in a point-to-point network.
        """
        # Create one router/switch per controller in the system
        self.routers = [GarnetRouter(router_id=i) for i in range(core_num)]
        #assert(core_num == 8)
        link_latency = 1
        link_count = 0

        # connect ext link
        for i, n in enumerate(controllers):
            #print(n.type)

            if n.type == "L0Cache_Controller":
                node_id = i
                router_id = node_id

            elif n.type == "L1Cache_Controller":
                node_id = i - core_num
                router_id = node_id
            
            elif n.type == "L2Cache_Controller":
                node_id = i - core_num * 2
                router_id = node_id

            else:
                node_id = i - core_num * 2 - l3_num
                router_id = node_id

            #print(router_id, n)
            assert(node_id < len(self.routers))
            assert(node_id >= 0)

            self.ext_links.append(
                GarnetExtLink(
                    link_id=link_count,
                    ext_node=n,
                    int_node=self.routers[router_id],
                    latency=link_latency,
                )
            )
            link_count += 1

        # Make a link from each controller to the router. The link goes
        # externally to the network.
        # self.ext_links = [
        #     GarnetExtLink(link_id=i, ext_node=c, int_node=self.routers[i])
        #     for i, c in enumerate(controllers)
        # ]

        # Make an "internal" link (internal to the network)
        # Create the mesh links.
        num_rows = 4
        num_columns = 4
        if core_num == 8:
            num_columns = 2
        elif core_num == 16:
            num_columns = 4
        else:
            assert(False)

        # East output to West input links (weight = 1)
        for row in range(num_rows):
            for col in range(num_columns):
                if col + 1 < num_columns:
                    east_out = col + (row * num_columns)
                    west_in = (col + 1) + (row * num_columns)
                    self.int_links.append(
                        GarnetIntLink(
                            link_id=link_count,
                            src_node=self.routers[east_out],
                            dst_node=self.routers[west_in],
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
                    self.int_links.append(
                        GarnetIntLink(
                            link_id=link_count,
                            src_node=self.routers[west_out],
                            dst_node=self.routers[east_in],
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
                    self.int_links.append(
                        GarnetIntLink(
                            link_id=link_count,
                            src_node=self.routers[north_out],
                            dst_node=self.routers[south_in],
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
                    self.int_links.append(
                        GarnetIntLink(
                            link_id=link_count,
                            src_node=self.routers[south_out],
                            dst_node=self.routers[north_in],
                            src_outport="South",
                            dst_inport="North",
                            latency=link_latency,
                            weight=2,
                        )
                    )
                    link_count += 1

        #network.int_links = self.int_links

        self.netifs = [
            GarnetNetworkInterface(id=i) for (i, n) in enumerate(self.ext_links)
        ]
        #network.netifs = self.netifs
