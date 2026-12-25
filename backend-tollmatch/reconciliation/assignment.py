from collections import defaultdict, deque


def optimal_assignment(candidates, forbidden=None):
    """Maximum-cardinality, minimum-cost assignment by augmenting paths."""
    links = {}
    owners = {}
    while True:
        distances = {}
        previous = {}
        queue = deque()
        queued = set()
        for row in sorted(candidates.keys() - links.keys()):
            node = (0, row)
            distances[node] = 0
            queue.append(node)
            queued.add(node)
        while queue:
            node = queue.popleft()
            queued.remove(node)
            kind, key = node
            if kind == 0:
                edges = (((1, event), cost) for event, cost in candidates[key].items()
                         if links.get(key) != event and forbidden != (key, event))
            elif key in owners:
                row = owners[key]
                edges = [((0, row), -candidates[row][key])]
            else:
                continue
            for target, cost in edges:
                distance = distances[node] + cost
                if target not in distances or distance < distances[target]:
                    distances[target] = distance
                    previous[target] = node
                    if target not in queued:
                        queue.append(target)
                        queued.add(target)
        available = [(cost, key) for (kind, key), cost in distances.items()
                     if kind == 1 and key not in owners]
        if not available:
            return links, (len(links), sum(candidates[row][event] for row, event in links.items()))
        _, event = min(available)
        while True:
            row = previous[(1, event)][1]
            old_event = links.get(row)
            owners[event] = row
            links[row] = event
            if old_event is None:
                break
            event = old_event


def unambiguous_assignments(candidates):
    """Find optimal assignments and hold rows whose optimal partner can vary."""
    by_event = defaultdict(set)
    for row, edges in candidates.items():
        for event in edges:
            by_event[event].add(row)
    links, ambiguous = {}, set()
    seen = set()
    for first in candidates:
        if first in seen:
            continue
        component = set()
        pending = [first]
        visited_events = set()
        while pending:
            row = pending.pop()
            if row in component:
                continue
            component.add(row)
            seen.add(row)
            for event in candidates[row].keys() - visited_events:
                visited_events.add(event)
                pending.extend(by_event[event] - component)
        edges = {row: candidates[row] for row in component}
        optimal, score = optimal_assignment(edges)
        if len(component) > 1 or len(visited_events) > 1:
            for row, event in optimal.items():
                alternative, other_score = optimal_assignment(edges, (row, event))
                if score == other_score:
                    ambiguous.update(key for key in optimal.keys() | alternative.keys()
                                     if optimal.get(key) != alternative.get(key))
        links.update((row, event) for row, event in optimal.items() if row not in ambiguous)
    return links, ambiguous
