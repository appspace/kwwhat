# 0015. Active drivers as identified drivers plus anonymous visits, an upper bound

- Status: Proposed
- Date: 2026-12-07
- Related: #211, ADR 0011; models/semantic/semantic_models.yml (drivers, visits)

## Context

The semantic layer had one driver count, `known_drivers_count`, on the `drivers` model. That model's time dimension is `first_seen_ts`, so with no period the measure counts every identified driver, but for any period it counts the drivers first seen in it: new drivers. A question about drivers active in a period had no metric, and the measure's name suggested it was one.

Active drivers can't be counted exactly. A visit with no `id_tag` belongs to the `__UNKNOWN__` driver: a failed plug-in, or an attempt rejected before authorization, has no identity. One person can make several such visits, and a person who authenticates more than 2 minutes after a failed anonymous plug-in starts a new visit, so a count of people isn't recoverable from the data.

## Decision

- Rename `known_drivers_count` to `new_drivers_count` and describe what it returns per period.
- Count active drivers on `visits`, cut by `visit_end_ts` like other visit metrics:
  - `active_identified_drivers`: distinct identified drivers with a visit in the period. A lower bound on active drivers.
  - `approximate_anonymous_active_drivers`: visits with no `id_tag`, each counted as one driver.
  - `active_drivers_upper_bound`: their sum, named as an upper bound.

## Alternatives considered

- Keep `known_drivers_count` and document it: the name would still read as active drivers in a period.
- Count only identified drivers: undercounts wherever anonymous visits are common, which is where failures are concentrated.
- Treat anonymous visits on one port within a time window as one person: a guess at identity that the visit grouping in ADR 0004 already makes once; repeating it with another window adds a second, unverifiable rule.
- Add new and returning driver metrics: whether a driver is returning depends on whether they were seen before the period starts, which a simple or derived metric can't express. That split stays a query.

## Consequences

- Queries using `known_drivers_count` must use `new_drivers_count`.
- `active_drivers_upper_bound` rises when visits shift from authenticated to anonymous, with no change in real demand. Compare `active_identified_drivers` on its own before reading a change as demand.
- The metrics are distinct counts, so they can't be summed across sub-periods or locations; MetricFlow recomputes them at each grain.
- Open PR #188 (driver-day activity and the MAD lifecycle) also defines driver activity. If it merges, its activity and these metrics need one basis, visit ends, as ADR 0011 already asks of it.
