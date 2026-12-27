"""TCGR-S research revision: conservative repair of explicitly bound artifacts.

Semantic bindings are supplied by the planner, not certified by the checker.
An artifact is (kind, scope, version); scope includes the educational object/use.
No node deletion, producer synthesis, or ambiguous producer selection is allowed.
"""

from copy import deepcopy
from collections import Counter


def artifact(value):
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        return None
    if not all(isinstance(x, str) and x.strip() and x != "?" for x in value):
        return None
    return tuple(value)


def identity(node):
    return (node.get("task"), artifact(node.get("output")))


def cyclic(nodes, edges):
    pending = set(nodes)
    while pending:
        roots = {v for v in pending if not any(a in pending and b == v for a, b in edges)}
        if not roots:
            return True
        pending -= roots
    return False


def check(graph, resources, catalog):
    errors = []
    nodes = graph.get("nodes", [])
    ids = [n.get("id") for n in nodes]
    by_id = {n.get("id"): n for n in nodes}
    edges = [tuple(e) for e in graph.get("edges", [])]
    if len(set(ids)) != len(ids) or len({identity(n) for n in nodes}) != len(nodes):
        errors.append("duplicate_identity")
    if cyclic(ids, edges):
        errors.append("cycle")
    known = {artifact(r["artifact"]): r["state"] for r in resources if artifact(r["artifact"])}
    for a, b in edges:
        if a not in by_id or b not in by_id:
            errors.append("dangling_edge")
        elif artifact(by_id[a].get("output")) is None or artifact(by_id[a].get("output")) not in [
            artifact(x) for x in by_id[b].get("inputs", [])
        ]:
            errors.append("incompatible_edge")
    for n in nodes:
        spec = catalog.get(n.get("task"))
        out = artifact(n.get("output"))
        ins = [artifact(x) for x in n.get("inputs", [])]
        if spec is None:
            errors.append("unknown_task")
            continue
        if out is None or any(x is None for x in ins):
            errors.append("unknown_binding")
            continue
        if (
            out[0] != spec["output"]
            or not set(spec["required"]).issubset({x[0] for x in ins})
            or any(x[0] not in spec["required"] + spec.get("optional", []) for x in ins)
        ):
            errors.append("signature")
        for need in ins:
            producers = [
                p for p in nodes if artifact(p.get("output")) == need and p["id"] != n["id"]
            ]
            connected = [p for p in producers if (p["id"], n["id"]) in edges]
            if len(producers) > 1 or (producers and need in known):
                errors.append("ambiguous_producer")
            elif need in known:
                if known[need] == "waiting" and list(need) not in n.get("awaits", []):
                    errors.append("unmarked_wait")
            elif len(connected) != 1:
                errors.append("unsatisfied_input")
        for wait in n.get("awaits", []):
            if artifact(wait) not in ins or known.get(artifact(wait)) != "waiting":
                errors.append("invalid_wait")
    return sorted(set(errors))


def repair(graph, resources, catalog):
    result = deepcopy(graph)
    nodes = result.get("nodes", [])
    ids = [n.get("id") for n in nodes]
    # Duplicate ids cannot be interpreted safely; preserve for feedback.
    if len(set(ids)) != len(ids):
        return result
    by_id = {n["id"]: n for n in nodes}
    edges = []
    for edge in result.get("edges", []):
        a, b = edge
        if (
            a in by_id
            and b in by_id
            and a != b
            and artifact(by_id[a].get("output")) is not None
            and artifact(by_id[a].get("output"))
            in [artifact(x) for x in by_id[b].get("inputs", [])]
            and (a, b) not in edges
        ):
            edges.append((a, b))
    known = {artifact(r["artifact"]): r["state"] for r in resources if artifact(r["artifact"])}
    for n in nodes:
        for raw in n.get("inputs", []):
            need = artifact(raw)
            if need is None:
                continue
            producers = [
                p for p in nodes if p["id"] != n["id"] and artifact(p.get("output")) == need
            ]
            if need in known:
                if known[need] == "waiting" and not producers:
                    n.setdefault("awaits", [])
                    if list(need) not in n["awaits"]:
                        n["awaits"].append(list(need))
            elif len(producers) == 1:
                edge = (producers[0]["id"], n["id"])
                if edge not in edges and not cyclic(ids, edges + [edge]):
                    edges.append(edge)
    result["edges"] = [list(e) for e in edges]
    return result


def representation(graph):
    nodes = graph.get("nodes", [])
    names = {n.get("id"): identity(n) for n in nodes}
    ns = Counter(identity(n) for n in nodes)
    es = Counter(
        (names.get(a, ("INVALID", a)), names.get(b, ("INVALID", b)))
        for a, b in graph.get("edges", [])
    )
    bs = Counter((identity(n), artifact(x)) for n in nodes for x in n.get("inputs", []))
    ws = Counter((identity(n), artifact(x)) for n in nodes for x in n.get("awaits", []))
    return ns, es, bs, ws


def f1(a, b):
    denom = sum(a.values()) + sum(b.values())
    return 2 * sum((a & b).values()) / denom if denom else 1.0


def metrics(graph, gold):
    a, b = representation(graph), representation(gold)
    unique = len({n.get("id") for n in graph.get("nodes", [])}) == len(
        graph.get("nodes", [])
    ) and all(c == 1 for c in a[0].values())
    return dict(
        exact=unique and a == b,
        node_f1=f1(a[0], b[0]),
        edge_f1=f1(a[1], b[1]),
        binding_f1=f1(a[2], b[2]),
        wait_f1=f1(a[3], b[3]),
    )


def select(graphs, resources, catalog, valid_first=False):
    pool = list(range(len(graphs)))
    if valid_first:
        valid = [i for i in pool if not check(graphs[i], resources, catalog)]
        pool = valid or pool

    def score(i):
        if len(graphs) == 1:
            return 1.0
        return sum(
            sum(f1(a, b) for a, b in zip(representation(graphs[i]), representation(g))) / 4
            for j, g in enumerate(graphs)
            if i != j
        ) / (len(graphs) - 1)

    return max(pool, key=score)
