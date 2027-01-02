"""Simulator-side recovery for missed turns. No controller access to routes."""

import libsumo as sim


def missed_turns(lanes, changed, apply):
    """Only stopped leaders at the line with no connector to their next edge."""
    for lane, length in lanes.items():
        vehicles = sim.lane.getLastStepVehicleIDs(lane)
        if not vehicles:
            continue
        v = vehicles[-1]
        car = sim.vehicle
        if (
            car.getLaneID(v) != lane
            or car.getWaitingTime(v) < 120
            or length - car.getLanePosition(v) > 2
        ):
            continue
        route = car.getRoute(v)[car.getRouteIndex(v) :]
        if len(route) < 2:
            continue
        links = sim.lane.getLinks(lane)
        exits = {sim.lane.getEdgeID(link[0]) for link in links}
        if route[1] in exits:
            continue
        event = {"vehicle": v, "lane": lane, "route": list(route)}
        if apply and v not in changed:
            choices = []
            accessible = {
                sim.lane.getEdgeID(link[0])
                for link in links
                if all(
                    "passenger" not in sim.lane.getDisallowed(segment)
                    for segment in (link[0], link[4])
                    if segment
                )
            }
            for edge in sorted(accessible):
                path = sim.simulation.findRoute(edge, route[-1], car.getTypeID(v))
                if path and path.edges and route[0] not in path.edges:
                    choices.append((path.travelTime, list(path.edges)))
            if choices:
                event["replacement"] = [route[0], *min(choices)[1]]
                car.setRoute(v, event["replacement"])
                changed.add(v)
        yield event
