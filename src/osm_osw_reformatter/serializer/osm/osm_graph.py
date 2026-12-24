from typing import List, Optional
import json
import pyproj
import osmium
import networkx as nx
from shapely.geometry import Point, mapping, shape
from ...config import FormatterConfig
from ..polygon_partition import partition_polygon
from ..geometry_cleanup import (
    clean_linestring_geometry,
    clean_polygon_geometry,
    clean_referenced_polygon_geometry,
    coordinates_equal,
)
from ..osw.osw_normalizer import DATASET_TAG, OSW_SCHEMA_ID, OSWPointNormalizer, OSWWayNormalizer, OSWNodeNormalizer, OSWLineNormalizer, OSWZoneNormalizer, OSWPolygonNormalizer


def _way_tags_as_custom_point(tags: dict) -> dict:
    point_tags = {}
    for key, value in tags.items():
        if key in {"lon", "lat", "geometry", "ndref", "segment"}:
            continue
        if key == "osm_id":
            point_tags["ext:osm_id"] = str(value)
        elif str(key).startswith("ext:"):
            point_tags[key] = value
        elif str(key).startswith("_"):
            continue
        else:
            point_tags[f"ext:{key}"] = value
    return point_tags


class OSMWayParser(osmium.SimpleHandler):
    def __init__(
        self,
        way_filter: Optional[callable],
        progressbar: Optional[callable] = None,
        config: FormatterConfig = None,
    ) -> None:
        osmium.SimpleHandler.__init__(self)
        self.G = nx.MultiDiGraph()
        self.config = config or FormatterConfig()
        if way_filter is None:
            self.way_filter = lambda w: True
        else:
            self.way_filter = way_filter
        self.progressbar = progressbar

    def way(self, w) -> None:
        if self.progressbar:
            self.progressbar.update(1)

        if not self.way_filter(w.tags):
            return

        d = {'osm_id': int(w.id)}

        tags = dict(w.tags)
        tags['osm_id'] = str(int(w.id))

        if "area" in tags and tags["area"] == "yes":
            return

        d2 = {**d, **OSWWayNormalizer(tags).normalize()}

        segment_n = 0
        for i in range(len(w.nodes) - 1):
            u = w.nodes[i]
            v = w.nodes[i + 1]

            if not u.location.valid() or not v.location.valid():
                continue
            # NOTE: why are the coordinates floats? Wouldn't fix
            # precision be better?
            u_ref = int(u.ref)
            u_lon = float(u.lon)
            u_lat = float(u.lat)
            v_ref = int(v.ref)
            v_lon = float(v.lon)
            v_lat = float(v.lat)

            # Skip consecutive duplicate nodes. They create zero-length segments.
            if u_ref == v_ref or coordinates_equal((u_lon, u_lat), (v_lon, v_lat)):
                if self.config.allow_zero_length_lines:
                    d3 = {**d2}
                    d3['segment'] = segment_n
                    d3['ndref'] = [u_ref, v_ref]
                    self.G.add_edges_from([(u_ref, v_ref, d3)])
                    self.G.add_node(u_ref, lon=u_lon, lat=u_lat)
                    self.G.add_node(v_ref, lon=v_lon, lat=v_lat)
                    segment_n += 1
                else:
                    self.G.add_node(u_ref, lon=u_lon, lat=u_lat, **_way_tags_as_custom_point(d2))
                del u
                del v
                continue

            d3 = {**d2}
            d3['segment'] = segment_n
            d3['ndref'] = [u_ref, v_ref]
            self.G.add_edges_from([(u_ref, v_ref, d3)])
            self.G.add_node(u_ref, lon=u_lon, lat=u_lat)
            self.G.add_node(v_ref, lon=v_lon, lat=v_lat)
            segment_n += 1
            del u
            del v

        del w


class OSMNodeParser(osmium.SimpleHandler):
    def __init__(self, G: nx.MultiDiGraph, node_filter: Optional[callable] = None,
                 progressbar: Optional[callable] = None) -> None:
        """

        :param G: MultiDiGraph that already has ways inserted as edges.
        :type G: nx.MultiDiGraph

        """
        osmium.SimpleHandler.__init__(self)
        self.G = G
        if node_filter is None:
            self.node_filter = lambda w: True
        else:
            self.node_filter = node_filter
        self.progressbar = progressbar

    def node(self, n) -> None:
        if self.progressbar:
            self.progressbar.update(1)

        if not self.node_filter(n.tags):
            return

        if n.id not in self.G.nodes:
            return

        d = {}

        tags = dict(n.tags)

        d2 = {**d, **OSWNodeNormalizer(tags).normalize()}

        self.G.add_node(n.id, **d2)


class OSMPointParser(osmium.SimpleHandler):
    def __init__(self, G: nx.MultiDiGraph, point_filter: Optional[callable] = None,
                 progressbar: Optional[callable] = None) -> None:
        """

        :param G: MultiDiGraph that already has ways inserted as edges.
        :type G: nx.MultiDiGraph

        """
        osmium.SimpleHandler.__init__(self)
        self.G = G
        if point_filter is None:
            self.point_filter = lambda w: True
        else:
            self.point_filter = point_filter
        self.progressbar = progressbar

    def node(self, n) -> None:
        if self.progressbar:
            self.progressbar.update(1)

        if not self.point_filter(n.tags):
            return

        tags = dict(n.tags)

        normalizer = OSWPointNormalizer(tags)
        normalized = normalizer.normalize()

        node_id = n.id if normalizer.is_custom() else "p" + str(n.id)
        self.G.add_node(node_id, lon=n.location.lon, lat=n.location.lat, **normalized)


class OSMLineParser(osmium.SimpleHandler):
    def __init__(self, G, line_filter=None, progressbar=None):
        """

        :param G: MultiDiGraph that already has ways inserted as edges.
        :type G: nx.MultiDiGraph

        """
        osmium.SimpleHandler.__init__(self)
        self.G = G
        if line_filter is None:
            self.line_filter = lambda w: True
        else:
            self.line_filter = line_filter
        self.progressbar = progressbar

    def way(self, w):
        if self.progressbar:
            self.progressbar.update(1)

        tags = dict(w.tags)
        if not self.line_filter(tags):
            return

        d = {}
        normalizer = OSWLineNormalizer(tags)

        is_closed = len(w.nodes) > 2 and w.nodes[0].ref == w.nodes[-1].ref
        # A closed way is an area, which the polygon parser handles.
        if is_closed and not (
            normalizer.is_fence() or normalizer.is_tree_row()
        ):
            return

        d2 = {**d, **normalizer.normalize()}

        ndref = []
        for i in range(len(w.nodes)):
            u = w.nodes[i]

            if not u.location.valid():
                continue

            u_lon = float(u.lon)
            u_lat = float(u.lat)

            ndref.append([u_lon, u_lat])
            del u
        
        d3 = {**d2}
        d3["ndref"] = ndref
        self.G.add_node("l" + str(w.id), **d3)

        del w


class OSMZoneParser(osmium.SimpleHandler):
    def __init__(self, G, zone_filter=None, progressbar=None):
        """

        :param G: MultiDiGraph that already has ways inserted as edges.
        :type G: nx.MultiDiGraph

        """
        osmium.SimpleHandler.__init__(self)
        self.G = G
        if zone_filter is None:
            self.zone_filter = lambda w: True
        else:
            self.zone_filter = zone_filter
        self.progressbar = progressbar

    def area(self, a):
        if self.progressbar:
            self.progressbar.update(1)

        if not self.zone_filter(a.tags):
            return
        
        # ``Area.id`` is an internal pyosmium identifier (2 * way ID for
        # way-derived areas), not the source OSM identifier. Keep the original
        # ID explicitly so it becomes the correct ``ext:osm_id`` on output.
        d = {'osm_id': int(a.orig_id())}
        tags = dict(a.tags)

        d2 = {**d, **OSWZoneNormalizer(tags).normalize()}

        exteriors_count = 0
        for exterior in a.outer_rings():
            ndref = []
            for i in range(len(exterior)):
                u = exterior[i]

                u_ref = int(u.ref)
                u_lon = float(u.lon)
                u_lat = float(u.lat)

                ndref.append(str(u_ref))
                self.G.add_node(u_ref, lon=u_lon, lat=u_lat)
                del u
            
            d3 = {**d2}
            d3["ndref"] = ndref

            # Add interior holes without nodes
            indref = []
            for inner in a.inner_rings(exterior):
                ndref = []
                for i in range(len(inner)):
                    u = inner[i]

                    u_lon = float(u.lon)
                    u_lat = float(u.lat)

                    ndref.append([u_lon, u_lat])
                indref.append(ndref)
            
            d3["indref"] = indref
            if exteriors_count > 0:
                self.G.add_node("z" + str(a.id) + str(exteriors_count), **d3)
            else:
                self.G.add_node("z" + str(a.id), **d3)
            exteriors_count = exteriors_count + 1


class OSMPolygonParser(osmium.SimpleHandler):
    def __init__(self, G, polygon_filter=None, progressbar=None):
        """

        :param G: MultiDiGraph that already has ways inserted as edges.
        :type G: nx.MultiDiGraph

        """
        osmium.SimpleHandler.__init__(self)
        self.G = G
        if polygon_filter is None:
            self.polygon_filter = lambda w: True
        else:
            self.polygon_filter = polygon_filter
        self.progressbar = progressbar

    def area(self, a):
        if self.progressbar:
            self.progressbar.update(1)

        tags = dict(a.tags)
        if not self.polygon_filter(tags):
            return

        # ``Area.id`` is an internal pyosmium identifier (2 * way ID for
        # way-derived areas), not the source OSM identifier. Keep the original
        # ID explicitly so it becomes the correct ``ext:osm_id`` on output.
        d = {'osm_id': int(a.orig_id())}
        normalizer = OSWPolygonNormalizer(tags)
        way_normalizer = OSWWayNormalizer(tags)
        line_normalizer = OSWLineNormalizer(tags)
        zone_normalizer = OSWZoneNormalizer(tags)

        # The way parser skips area=yes, so cycleway and track areas would be lost
        # here if they were left to it. OSW has no type for them: keep them custom.
        is_custom_area = tags.get("area") == "yes" and tags.get("highway") in {"cycleway", "track"}
        if normalizer.is_custom() and not is_custom_area and (
            way_normalizer.filter()
            or line_normalizer.is_fence()
            or line_normalizer.is_tree_row()
            or zone_normalizer.is_pedestrian()
        ):
            return

        d2 = {**d, **normalizer.normalize()}

        exteriors_count = 0
        for exterior in a.outer_rings():
            ndref = []
            for i in range(len(exterior)):
                u = exterior[i]

                u_lon = float(u.lon)
                u_lat = float(u.lat)

                ndref.append([u_lon, u_lat])
                del u
            
            d3 = {**d2}
            d3["ndref"] = ndref

            # Add interior holes without nodes
            indref = []
            for inner in a.inner_rings(exterior):
                ndref = []
                for i in range(len(inner)):
                    u = inner[i]

                    u_lon = float(u.lon)
                    u_lat = float(u.lat)

                    ndref.append([u_lon, u_lat])
                indref.append(ndref)
            
            d3["indref"] = indref
            if exteriors_count > 0:
                self.G.add_node("g" + str(a.id) + str(exteriors_count), **d3)
            else:
                self.G.add_node("g" + str(a.id), **d3)
            exteriors_count = exteriors_count + 1

class OSMTaggedNodeParser(osmium.SimpleHandler):
    def __init__(self, G: nx.MultiDiGraph, node_filter: Optional[callable] = None,
                 point_filter: Optional[callable] = None) -> None:

        osmium.SimpleHandler.__init__(self)
        self.G = G
        self.node_filter = node_filter or (lambda tags: False)
        self.point_filter = point_filter or (lambda tags: False)

    def node(self, n):
        if not n.tags or len(n.tags) == 0:
            return

        tags = dict(n.tags)

        if self.node_filter(tags):
            normalized = OSWNodeNormalizer(tags).normalize()
            if normalized:
                self.G.add_node(n.id, lon=n.location.lon, lat=n.location.lat, **normalized)
            return

        if self.point_filter(tags):
            normalizer = OSWPointNormalizer(tags)
            normalized = normalizer.normalize()
            if normalized:
                node_id = n.id if normalizer.is_custom() else "p" + str(n.id)
                self.G.add_node(node_id, lon=n.location.lon, lat=n.location.lat, **normalized)

class OSMGraph:
    def __init__(self, G: nx.MultiDiGraph = None) -> None:
        if G is not None:
            self.G = G

        # Geodesic distance calculator. Assumes WGS84-like geometries.
        self.geod = pyproj.Geod(ellps='WGS84')

    def node(self, n):
        if len(n.tags) > 0 and n.id not in self.G.nodes:
            d = dict(n.tags)
            self.G.add_node(n.id, lon=n.location.lon, lat=n.location.lat, **d)

    @classmethod
    def from_osm_file(
      self, osm_file, way_filter: Optional[callable] = None, node_filter: Optional[callable] = None,
      point_filter: Optional[callable] = None, line_filter: Optional[callable] = None, zone_filter: Optional[callable] = None, 
      polygon_filter: Optional[callable] = None, progressbar: Optional[callable] = None,
      config: FormatterConfig = None
    ):
        way_parser = OSMWayParser(
            way_filter,
            progressbar=progressbar,
            config=config,
        )
        way_parser.apply_file(osm_file, locations=True)
        G = way_parser.G
        del way_parser

        node_parser = OSMNodeParser(G, node_filter, progressbar=progressbar)
        node_parser.apply_file(osm_file)
        G = node_parser.G
        del node_parser

        point_parser = OSMPointParser(G, point_filter, progressbar=progressbar)
        point_parser.apply_file(osm_file)
        G = point_parser.G
        del point_parser

        line_parser = OSMLineParser(G, line_filter, progressbar=progressbar)
        line_parser.apply_file(osm_file, locations=True)
        G = line_parser.G
        del line_parser

        # --- PATCH START: Add all loose/tagged nodes ---
        tagged_node_parser = OSMTaggedNodeParser(G, node_filter, point_filter)
        tagged_node_parser.apply_file(osm_file)
        G = tagged_node_parser.G
        del tagged_node_parser
        # --- PATCH END ---

        zone_parser = OSMZoneParser(G, zone_filter, progressbar=progressbar)
        zone_parser.apply_file(osm_file)
        G = zone_parser.G
        del zone_parser

        polygon_parser = OSMPolygonParser(G, polygon_filter, progressbar=progressbar)
        polygon_parser.apply_file(osm_file)
        G = polygon_parser.G
        del polygon_parser

        return OSMGraph(G)

    def simplify(self) -> None:
        '''Simplifies graph by merging way segments of degree 2 - i.e.
        continuations.

        '''
        # Do not simplify edges that share a node with a zone
        zone_nodes = set()
        for node, d in self.G.nodes(data=True):
            if OSWZoneNormalizer.osw_zone_filter(d):
                zone_nodes.update(d["ndref"])

        # Structure is way_id: (node, segment_number). This makes it easy to
        # sort on-the-fly.
        remove_nodes = {}

        for node, d in self.G.nodes(data=True):
            if OSWNodeNormalizer.osw_node_filter(d):
                # Skip if this is a node feature of interest, e.g. kerb ramp
                continue

            if str(node) in zone_nodes:
                # Do not simplify edges that share a node with a zone
                continue

            predecessors = list(self.G.predecessors(node))
            successors = list(self.G.successors(node))

            if node in predecessors or node in successors:
                # A zero-length edge is a self-loop, so the node looks like a
                # degree-2 continuation of its own way. Splicing it in would
                # make it an internal node and delete both it and the edge.
                continue

            if (len(predecessors) == 1) and (len(successors) == 1):
                # Only one predecessor and one successor - ideal internal node
                # to remove from the graph, merging its location data into other
                # edges.
                node_in = predecessors[0]
                node_out = successors[0]
                edge_in = self.G[node_in][node][0]
                edge_out = self.G[node][node_out][0]

                # Only one exception: we shouldn't remove a node that's shared
                # between two different ways: this is an important decision
                # point for some paths.
                if edge_in['osm_id'] != edge_out['osm_id']:
                    continue

                node_data = (node_in, node, node_out, edge_in['segment'])

                # Group by way
                edge_id = edge_in['osm_id']
                if edge_id in remove_nodes:
                    remove_nodes[edge_id].append(node_data)
                else:
                    remove_nodes[edge_id] = [node_data]

        for way_id, node_data in remove_nodes.items():
            # Sort by segment number
            sorted_node_data = list(sorted(node_data, key=lambda x: x[3]))

            # First node matches last node_out?
            is_circular = sorted_node_data[0][1] == sorted_node_data[-1][2]

            # Split into lists of neighboring nodes
            neighbors_list = []

            neighbors = [sorted_node_data.pop(0)]
            for node_in, node, node_out, segment_n in sorted_node_data:
                if (segment_n - neighbors[-1][3]) != 1:
                    # Not neighbors!
                    neighbors_list.append(neighbors)
                    neighbors = [(node_in, node, node_out, segment_n)]
                else:
                    # Neighbors!
                    neighbors.append((node_in, node, node_out, segment_n))
            neighbors_list.append(neighbors)

            # Detect neighbors in circular ways which are not completely disjoint from other ways
            if is_circular and len(neighbors_list) > 1:
                # Combine first and last neighbor lists
                neighbors_list[-1].extend(neighbors_list.pop(0))
            elif is_circular and len(neighbors) > 1:
                # A closed way that meets no other way: every node is a
                # continuation. Keep the one that closes it as the endpoint, or
                # the whole loop would be spliced away.
                neighbors.pop()
            
            # Remove internal nodes by group
            for neighbors in neighbors_list:
                u, v, w, segment_n = neighbors[0]
                # FIXME: this try/except is a hack to avert an uncommon and
                # unexplored edge case. Come back and fix!
                try:
                    edge_data = self.G[u][v][0]
                except KeyError:
                    continue
                ndref = edge_data['ndref']
                self.G.remove_edge(u, v)
                for node_in, node, node_out, segment_n in neighbors:
                    ndref.append(node_out)
                    # Remove intervening edge
                    try:
                        self.G.remove_edge(node, node_out)
                    except nx.exception.NetworkXError:
                        pass
                self.G.add_edges_from([(u, node_out, edge_data)])

    def construct_geometries(
        self,
        progressbar: Optional[callable] = None,
        config: FormatterConfig = None,
    ) -> None:
        '''Given the current list of node references per edge, construct
        geometry.

        '''
        config = config or FormatterConfig()
        internal_nodes = []
        edges_to_remove = []
        for u, v, key, d in list(self.G.edges(keys=True, data=True)):
            coords = []
            for ref in d['ndref']:
                # FIXME: is this the best way to retrieve node attributes?
                node_d = self.G._node[ref]
                coords.append((node_d['lon'], node_d['lat']))

            geometry = clean_linestring_geometry(
                coords,
                allow_zero_length_lines=config.allow_zero_length_lines,
            )
            if geometry is None:
                edges_to_remove.append((u, v, key))
                continue

            d['geometry'] = geometry
            if not OSWWayNormalizer(d).is_custom():  # custom edges have no length field
                d['length'] = round(self.geod.geometry_length(geometry), 1)
            internal_nodes = internal_nodes + d["ndref"][1:len(d["ndref"])-1]
            del d['ndref']
            if progressbar:
                progressbar.update(1)

        removed_edge_nodes = set()
        for u, v, key in edges_to_remove:
            self.G.remove_edge(u, v, key)
            removed_edge_nodes.update((u, v))

        zone_node_refs_before_cleanup = set()
        for _n, _d in self.G.nodes(data=True):
            w_ids = _d.get("ndref")
            if isinstance(w_ids, list) and OSWZoneNormalizer.osw_zone_filter(_d):
                for ref in w_ids:
                    zone_node_refs_before_cleanup.add(ref)
                    try:
                        zone_node_refs_before_cleanup.add(int(ref))
                    except (TypeError, ValueError):
                        pass

        orphan_topology_nodes = []
        for node in removed_edge_nodes:
            if node not in self.G.nodes:
                continue
            if node in zone_node_refs_before_cleanup:
                continue
            node_data = self.G.nodes[node]
            if self.G.degree(node) == 0 and set(node_data.keys()).issubset({"lon", "lat"}):
                orphan_topology_nodes.append(node)
        if orphan_topology_nodes:
            self.G.remove_nodes_from(orphan_topology_nodes)

        nodes_to_remove = []
        for n, d in list(self.G.nodes(data=True)):
            if OSWZoneNormalizer.osw_zone_filter(d):
                ndref = d.get("ndref")
                indref = d.get("indref", [])
                if not ndref:
                    nodes_to_remove.append(n)
                    continue
                ref_coords = []
                for ref in ndref:
                    node_d = self.G._node[int(ref)]
                    ref_coords.append((ref, (node_d["lon"], node_d["lat"])))

                geometry, cleaned_refs = clean_referenced_polygon_geometry(
                    ref_coords,
                    indref,
                )
                if geometry is None:
                    nodes_to_remove.append(n)
                    continue
                d["geometry"] = geometry

                d["_w_id"] = cleaned_refs
                d.pop("indref", None)
                d.pop("ndref", None)

                if progressbar:
                    progressbar.update(1)
            elif "ndref" in d and "indref" in d:
                ndref = d.get("ndref")
                indref = d.get("indref", [])
                if not ndref:
                    nodes_to_remove.append(n)
                    continue
                geometry = clean_polygon_geometry(ndref, indref)
                if geometry is None:
                    nodes_to_remove.append(n)
                    continue
                d["geometry"] = geometry

                d.pop("ndref", None)
                d.pop("indref", None)

                if progressbar:
                    progressbar.update(1)
            elif "ndref" in d:
                ndref = d.get("ndref")
                if not ndref:
                    nodes_to_remove.append(n)
                    continue
                geometry = clean_linestring_geometry(
                    ndref,
                    allow_zero_length_lines=config.allow_zero_length_lines,
                )
                if geometry is None:
                    nodes_to_remove.append(n)
                    continue
                d["geometry"] = geometry
                d["length"] = round(self.geod.geometry_length(geometry), 1)
                d.pop("ndref", None)
                if progressbar:
                    progressbar.update(1)
            else:
                geometry = Point(d["lon"], d["lat"])
                d["geometry"] = geometry
                if progressbar:
                    progressbar.update(1)
                
        if nodes_to_remove:
            self.G.remove_nodes_from(nodes_to_remove)

        # Protect zone boundary nodes: even if they ended up in internal_nodes
        # due to circular-way simplification edge cases, they must not be removed
        # because zones' _w_id still references them and to_geojson() needs to
        # remap those IDs to sequential _id values.
        zone_boundary_ids = set()
        for _n, _d in self.G.nodes(data=True):
            w_ids = _d.get("_w_id")
            if isinstance(w_ids, list):
                for ref in w_ids:
                    try:
                        zone_boundary_ids.add(int(ref))
                    except (TypeError, ValueError):
                        pass
        if zone_boundary_ids:
            internal_nodes = [n for n in internal_nodes if n not in zone_boundary_ids]
        self.G.remove_nodes_from(internal_nodes)

    def to_undirected(self):
        if self.G.is_multigraph():
            G = nx.MultiGraph(self.G)
        else:
            G = nx.Graph(self.G)
        return OSMGraph(G)

    def get_graph(self) -> nx.MultiDiGraph:
        return self.G

    def filter_edges(self, func: callable):
        # TODO: put this in a 'copy-like' function
        if self.G.is_multigraph():
            if self.G.is_directed():
                G = nx.MultiDiGraph()
            else:
                G = nx.MultiGraph()
        else:
            if self.G.is_directed():
                G = nx.DiGraph()
            else:
                G = nx.Graph()

        for u, v, d in self.G.edges(data=True):
            if func(u, v, d):
                G.add_edge(u, v, **d)

        # Copy in node data
        for node in G.nodes:
            d = self.G._node[node]
            G.add_node(node, **d)

        return OSMGraph(G)

    def is_multigraph(self) -> bool:
        return self.G.is_multigraph()

    def is_directed(self) -> bool:
        return self.G.is_directed()

    def to_geojson(self, *args, config: FormatterConfig = None) -> None:
        config = config or FormatterConfig()
        OSW_JSON_HEADER = {"$schema": OSW_SCHEMA_ID, "type": "FeatureCollection"}
        nodes_path = args[0]
        edges_path = args[1]
        points_path = args[2]
        lines_path = args[3]
        zones_path = args[4]
        polygons_path = args[5]

        edge_id_counter = 1
        node_id_counter = 1
        point_id_counter = 1
        line_id_counter = 1
        zone_id_counter = 1
        polygon_id_counter = 1

        def _source_id(node_key):
            id_str = str(node_key)
            if isinstance(node_key, str) and id_str[:1] in {"p", "l", "z", "g"}:
                return id_str[1:]
            return id_str

        def _assign_ids(properties, new_id, source_id):
            properties["_id"] = str(new_id)
            if "ext:osm_id" not in properties:
                properties["ext:osm_id"] = str(properties.get("osm_id", source_id))
            properties.pop("osm_id", None)
            properties.pop(DATASET_TAG, None)

        def _remap_node_ref(ref, node_id_map):
            if ref in node_id_map:
                return node_id_map[ref]
            try:
                ref_int = int(ref)
            except (TypeError, ValueError):
                ref_int = None
            if ref_int is not None and ref_int in node_id_map:
                return node_id_map[ref_int]
            return str(ref)

        node_features = []
        point_features = []
        line_features = []
        zone_features = []
        polygon_features = []
        node_id_map = {}
        zone_node_refs = set()
        for _, d in self.G.nodes(data=True):
            if OSWZoneNormalizer.osw_zone_filter(d):
                w_ids = d.get("_w_id", d.get("ndref", []))
                if not isinstance(w_ids, list):
                    w_ids = [w_ids]
                for ref in w_ids:
                    zone_node_refs.add(ref)
                    zone_node_refs.add(str(ref))
                    try:
                        zone_node_refs.add(int(ref))
                    except (TypeError, ValueError):
                        pass

        for n, d in self.G.nodes(data=True):
            d_copy = {**d}
            source_id = _source_id(n)
            geometry_obj = d_copy.pop("geometry")
            geometry = mapping(geometry_obj)
            geometry_type = geometry_obj.geom_type
            is_topology_node = geometry_type == "Point" and self.G.degree(n) > 0
            is_zone_node = geometry_type == "Point" and n in zone_node_refs

            if is_topology_node or is_zone_node:
                _assign_ids(d_copy, node_id_counter, source_id)
                node_id_map[n] = d_copy["_id"]
                node_id_counter += 1

                if 'lon' in d_copy:
                    d_copy.pop('lon')

                if 'lat' in d_copy:
                    d_copy.pop('lat')

                node_features.append(
                    {'type': 'Feature', 'geometry': geometry, 'properties': d_copy}
                )
            elif geometry_type == "Point" and OSWPointNormalizer.osw_point_filter(d):
                _assign_ids(d_copy, point_id_counter, source_id)
                point_id_counter += 1

                if "lon" in d_copy:
                    d_copy.pop("lon")

                if "lat" in d_copy:
                    d_copy.pop("lat")

                point_features.append(
                    {"type": "Feature", "geometry": geometry, "properties": d_copy}
                )
            elif geometry_type == "LineString":
                _assign_ids(d_copy, line_id_counter, source_id)
                line_id_counter += 1

                line_features.append(
                    {"type": "Feature", "geometry": geometry, "properties": d_copy}
                )
            elif geometry_type == "Polygon" and OSWZoneNormalizer.osw_zone_filter(d):
                _assign_ids(d_copy, zone_id_counter, source_id)
                zone_id_counter += 1

                zone_features.append(
                    {"type": "Feature", "geometry": geometry, "properties": d_copy}
                )
            elif geometry_type == "Polygon":
                try:
                    parts = partition_polygon(
                        geometry_obj, config.max_geometry_vertices, config.coordinate_precision,
                    )
                except ValueError as error:
                    raise ValueError(f"Cannot export source polygon '{source_id}': {error}") from error
                for part in parts:
                    properties = {**d_copy}
                    _assign_ids(properties, polygon_id_counter, source_id)
                    polygon_id_counter += 1
                    polygon_features.append(
                        {"type": "Feature", "geometry": mapping(part), "properties": properties}
                    )
            else:
                _assign_ids(d_copy, node_id_counter, source_id)
                node_id_map[n] = d_copy["_id"]
                node_id_counter += 1

                if 'lon' in d_copy:
                    d_copy.pop('lon')

                if 'lat' in d_copy:
                    d_copy.pop('lat')

                node_features.append(
                    {'type': 'Feature', 'geometry': geometry, 'properties': d_copy}
                )

        for zone_feature in zone_features:
            props = zone_feature.get("properties", {})
            w_ids = props.get("_w_id")
            if isinstance(w_ids, list):
                props["_w_id"] = [str(_remap_node_ref(ref, node_id_map)) for ref in w_ids]
            elif w_ids is not None:
                props["_w_id"] = str(_remap_node_ref(w_ids, node_id_map))

        edge_features = []
        for u, v, d in self.G.edges(data=True):
            d_copy = {**d}
            d_copy['_id'] = str(edge_id_counter)
            edge_id_counter += 1
            d_copy['_u_id'] = str(node_id_map.get(u, u))
            d_copy['_v_id'] = str(node_id_map.get(v, v))

            d_copy['ext:osm_id'] = str(d['osm_id'])

            if 'osm_id' in d_copy:
                d_copy.pop('osm_id')

            if 'segment' in d_copy:
                d_copy.pop('segment')
            d_copy.pop(DATASET_TAG, None)

            geometry = mapping(d_copy.pop('geometry'))

            edge_features.append(
                {'type': 'Feature', 'geometry': geometry, 'properties': d_copy}
            )
        edges_fc = {**OSW_JSON_HEADER, **{"features": edge_features}}

        nodes_fc = {**OSW_JSON_HEADER, **{"features": node_features}}
        points_fc = {**OSW_JSON_HEADER, **{"features": point_features}}
        lines_fc = {**OSW_JSON_HEADER, **{"features": line_features}}
        zones_fc = {**OSW_JSON_HEADER, **{"features": zone_features}}
        polygons_fc = {**OSW_JSON_HEADER, **{"features": polygon_features}}

        if len(edge_features) > 0:
            with open(edges_path, 'w') as f:
                json.dump(edges_fc, f, indent=2)

        if len(node_features) > 0:
            with open(nodes_path, 'w') as f:
                json.dump(nodes_fc, f, indent=2)

        if len(point_features) > 0:
            with open(points_path, "w") as f:
                json.dump(points_fc, f, indent=2)

        if len(line_features) > 0:
            with open(lines_path, "w") as f:
                json.dump(lines_fc, f, indent=2)

        if len(zone_features) > 0:
            with open(zones_path, "w") as f:
                json.dump(zones_fc, f, indent=2)

        if len(polygon_features) > 0:
            with open(polygons_path, "w") as f:
                json.dump(polygons_fc, f, indent=2)

    @classmethod
    def from_geojson(cls, nodes_path, edges_path):
        with open(nodes_path) as f:
            nodes_fc = json.load(f)

        with open(edges_path) as f:
            edges_fc = json.load(f)

        G = nx.MultiDiGraph()
        osm_graph = cls(G=G)

        for node_feature in nodes_fc['features']:
            props = node_feature['properties']
            n = props.pop('_id')
            props['geometry'] = shape(node_feature['geometry'])
            G.add_node(n, **props)

        for edge_feature in edges_fc['features']:
            props = edge_feature['properties']
            u = props.pop('_u_id')
            v = props.pop('_v_id')
            props['geometry'] = shape(edge_feature['geometry'])
            G.add_edges_from([(u, v, props)])

        return osm_graph
