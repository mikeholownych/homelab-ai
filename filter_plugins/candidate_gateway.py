"""Keep candidate gateway configuration valid while a production pool is borrowed."""


def _active_pools(workers):
    pools = set()
    for worker in workers or []:
        if isinstance(worker, dict) and worker.get("state", "running") != "stopped":
            pools.add(worker.get("pool", "lead"))
    return pools


def candidate_gateway_routes(routes, workers):
    active = _active_pools(workers)
    result = []
    for route in routes or []:
        if not isinstance(route, dict):
            continue
        updated = dict(route)
        fallback = [pool for pool in updated.get("fallback", []) if pool in active]
        if updated.get("pool") not in active:
            if not fallback:
                continue
            updated["pool"] = fallback.pop(0)
        if "fallback" in updated:
            updated["fallback"] = fallback
        result.append(updated)
    return result


def candidate_gateway_aliases(aliases, workers):
    active = _active_pools(workers)
    return {
        name: value
        for name, value in (aliases or {}).items()
        if isinstance(value, dict) and value.get("pool") in active
    }


class FilterModule:
    def filters(self):
        return {
            "candidate_gateway_routes": candidate_gateway_routes,
            "candidate_gateway_aliases": candidate_gateway_aliases,
        }
