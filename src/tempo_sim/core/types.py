"""What every kernel shares: constants, random streams and the Warp structures holding the state."""

import warp as wp

RED, GREEN, YELLOW = 0, 1, 2
FAR = 1.0e6  # m or s, nothing in sight
STOPPED = 0.1  # m/s
PACK = 4096  # vehicle slots that fit in a packed (position, slot) integer
NOBODY = 2**31 - 1  # empty value of the arrays filled with a minimum

# Purposes of the random streams. A stream depends on (city seed, user, purpose), never on the
# controller: the same seed gives the same traffic whatever the lights do.
R_ARRIVAL, R_DRIVER, R_ROUTE, R_NOISE, R_WALK, R_SENSE, R_FAIL, R_BLOCK, R_LAPSE = range(9)


@wp.func
def stream(seed: int, user: int, purpose: int, k: int) -> wp.uint32:
    """Independent random stream for (city, user, purpose, k)."""
    a = wp.rand_init(seed, user)
    return wp.rand_init(int(a), purpose * 1000003 + k)


@wp.struct
class Net:
    n_lanes: int
    n_junctions: int
    n_walks: int
    el_len: wp.array(dtype=wp.float32)
    el_speed: wp.array(dtype=wp.float32)  # limit, m/s
    el_free: wp.array(dtype=wp.float32)  # mean speed of free drivers, m/s
    el_edge: wp.array(dtype=wp.int32)
    el_from: wp.array(dtype=wp.int32)
    el_to: wp.array(dtype=wp.int32)
    el_junction: wp.array(dtype=wp.int32)
    el_group: wp.array(dtype=wp.int32)
    el_walk: wp.array(dtype=wp.int32)
    el_turn: wp.array(dtype=wp.int32)
    el_turns: wp.array(dtype=wp.int32)
    el_cell0: wp.array(dtype=wp.int32)
    lane_m0: wp.array(dtype=wp.int32)
    lane_nm: wp.array(dtype=wp.int32)
    edge_lane0: wp.array(dtype=wp.int32)
    edge_lanes: wp.array(dtype=wp.int32)
    edge_n0: wp.array(dtype=wp.int32)
    next_edge: wp.array(dtype=wp.int32)
    conf0: wp.array(dtype=wp.int32)
    conf_other: wp.array(dtype=wp.int32)
    conf_yield: wp.array(dtype=wp.int32)
    walk_len: wp.array(dtype=wp.float32)
    walk_junction: wp.array(dtype=wp.int32)
    walk_group: wp.array(dtype=wp.int32)
    phase_green: wp.array3d(dtype=wp.int32)
    n_phases: wp.array(dtype=wp.int32)
    n_plan: wp.array(dtype=wp.int32)  # phases of the fixed plan, the rest phase comes after them
    rest: wp.array(dtype=wp.int32)  # phase with every light red, or -1
    n_groups: wp.array(dtype=wp.int32)
    group_ped: wp.array2d(dtype=wp.int32)
    group_phase: wp.array2d(dtype=wp.int32)
    min_green: wp.array2d(dtype=wp.int32)
    plan_green: wp.array2d(dtype=wp.int32)
    plan_phase: wp.array(dtype=wp.int32)
    plan_timer: wp.array(dtype=wp.int32)  # negative while the first phase is not due yet
    change_steps: wp.array3d(dtype=wp.int32)
    hold_steps: wp.array4d(dtype=wp.int32)  # part of a change during which a group stays green


@wp.struct
class Params:
    dt: float
    accel: float
    accel_cv: float
    decel: float
    headway: float
    headway_cv: float
    min_gap: float
    exit_margin: float
    speed_factor_cv: float
    rush_share: float
    rush_gain: float
    light_sight: float
    reaction: float
    reaction_cv: float
    yellow_decel: float
    yellow_decel_cv: float
    critical_gap: float
    critical_gap_cv: float
    noise: float
    block_junction_prob: float
    courtesy_wait: float
    distraction_share: float
    distraction_delay: float
    late_clearing: float
    mass: float
    inertia: float
    rolling: float
    drag_area: float
    engine: float
    idling: float
    motor: float
    regeneration: float
    auxiliary: float
    hard_braking: float
    max_braking: float
    length: float
    length_std: float
    walk_speed: float
    walk_speed_std: float
    yellow_steps: int
    max_wait_steps: int
    max_wait_ped_steps: int
    watchdog_steps: int
    recovery_steps: int
    call_distance: float
    rest_anticipation: float
    camera_range: float
    miss_near: float
    miss_far: float
    far_from: float
    stopped_speed: float
    hidden_time: float
    cooldown: float
    min_gain: float
    crowded_gap: float
    margin: float
    front_headway: float
    rear_headway: float
    urgent_distance: float
    give_up_wait: float
    bin_seconds: float


@wp.struct
class Vehicles:
    """``[city, slot]``. ``el`` is -1 for a free slot, positions are those of the front bumper."""

    el: wp.array2d(dtype=wp.int32)
    pos: wp.array2d(dtype=wp.float32)
    speed: wp.array2d(dtype=wp.float32)
    moved: wp.array2d(dtype=wp.float32)  # distance covered during the last step
    uid: wp.array2d(dtype=wp.int32)
    dest: wp.array2d(dtype=wp.int32)
    next_edge: wp.array2d(dtype=wp.int32)
    plan: wp.array2d(dtype=wp.int32)  # movement the current lane offers towards next_edge, or -1
    last_move: wp.array2d(dtype=wp.int32)  # last movement used
    hops: wp.array2d(dtype=wp.int32)
    start: wp.array2d(dtype=wp.float32)
    wait: wp.array2d(dtype=wp.float32)  # time stopped since the last start
    waited: wp.array2d(dtype=wp.float32)  # total time stopped
    lane_age: wp.array2d(dtype=wp.float32)
    length: wp.array2d(dtype=wp.float32)
    accel: wp.array2d(dtype=wp.float32)
    headway: wp.array2d(dtype=wp.float32)
    factor: wp.array2d(dtype=wp.float32)
    reaction: wp.array2d(dtype=wp.float32)
    yellow_decel: wp.array2d(dtype=wp.float32)
    gap: wp.array2d(dtype=wp.float32)
    lapse: wp.array2d(dtype=wp.float32)  # time a distracted driver still needs before starting again, s


@wp.struct
class Signals:
    """``[city, junction]``. While ``change`` > 0 the junction moves from ``phase`` to ``target``."""

    phase: wp.array2d(dtype=wp.int32)
    target: wp.array2d(dtype=wp.int32)
    timer: wp.array2d(dtype=wp.int32)  # steps in the current green
    phase_time: wp.array2d(dtype=wp.float32)  # the same in seconds, for controllers
    change: wp.array2d(dtype=wp.int32)  # steps left before the target turns green
    silence: wp.array2d(dtype=wp.int32)  # steps without an order
    healthy: wp.array2d(dtype=wp.int32)  # steps of regular orders during a fallback
    fallback: wp.array2d(dtype=wp.int32)
    allowed: wp.array3d(dtype=wp.int32)  # [city, junction, phase], orders accepted now
    light: wp.array3d(dtype=wp.int32)  # [city, junction, group]
    age: wp.array3d(dtype=wp.int32)  # steps in the current light
    wait: wp.array3d(dtype=wp.int32)  # steps the oldest user of the group has waited
    call: wp.array3d(dtype=wp.int32)  # someone is waiting for this group
    near: wp.array2d(dtype=wp.int32)  # someone is coming, a junction with nobody near may rest in red


@wp.struct
class Scratch:
    """Rebuilt at every step from the state at time t."""

    cell: wp.array2d(dtype=wp.int32)
    occupied: wp.array2d(dtype=wp.int32)  # vehicles on or not yet clear of a movement
    arrival: wp.array2d(dtype=wp.float32)  # soonest arrival at the stop line, per movement
    courteous: wp.array2d(dtype=wp.int32)  # 1 if a vehicle waited so long that it lets others in
    tail: wp.array2d(dtype=wp.int32)  # last vehicle of a lane, packed
    overhang: wp.array2d(dtype=wp.int32)  # vehicle leaving a lane whose rear is still on it, packed
    inbound: wp.array2d(dtype=wp.int32)  # dm taken in a lane by the vehicles in the junction heading to it
    walking: wp.array2d(dtype=wp.int32)  # pedestrians on a crosswalk
    claim: wp.array2d(dtype=wp.int32)
    want: wp.array2d(dtype=wp.int32)  # lane a vehicle asks for


@wp.struct
class Walkers:
    """``[city, crosswalk, slot]``. ``x`` is -2 when free, -1 when waiting, else the progress."""

    x: wp.array3d(dtype=wp.float32)
    wait: wp.array3d(dtype=wp.float32)
    speed: wp.array3d(dtype=wp.float32)
    count: wp.array2d(dtype=wp.int32)  # arrivals so far


@wp.struct
class Reading:
    """What the sensors deliver. ``[city, lane]``, ``[city, lane, loop]`` or ``[city, crosswalk]``."""

    stopped: wp.array2d(dtype=wp.float32)  # vehicles in the camera zone
    moving: wp.array2d(dtype=wp.float32)
    next_arrival: wp.array2d(dtype=wp.float32)  # s, FAR when nobody comes
    fastest: wp.array2d(dtype=wp.float32)  # highest speed in the camera zone, m/s
    passages: wp.array3d(dtype=wp.float32)  # over each loop during the last period
    occupied: wp.array3d(dtype=wp.float32)  # 1 if a vehicle stood on the loop during the period
    walkers: wp.array2d(dtype=wp.float32)  # pedestrians waiting
    walkers_wait: wp.array2d(dtype=wp.float32)  # longest wait, s


@wp.struct
class Source:
    """Demand. ``[city, entry]`` for the state, ``[entry, bin]`` for the flows."""

    edge: wp.array(dtype=wp.int32)
    rate: wp.array2d(dtype=wp.float32)  # vehicles per second
    peak: wp.array(dtype=wp.float32)  # highest rate of each entry
    walk_rate: wp.array2d(dtype=wp.float32)
    share: wp.array(dtype=wp.float32)
    od: wp.array3d(dtype=wp.float32)  # [bin, entry, exit] cumulated, empty without od
    hop: wp.array3d(dtype=wp.int32)  # [city, exit, edge]
    use_od: int
    variation: float  # of each entry from one day to the next
    scale: wp.array2d(dtype=wp.float32)  # demand multiplier of each entry
    walk_scale: wp.array(dtype=wp.float32)  # per city
    next_time: wp.array2d(dtype=wp.float32)
    draws: wp.array2d(dtype=wp.int32)
    arrivals: wp.array2d(dtype=wp.int32)
    inserted: wp.array2d(dtype=wp.int32)
    due: wp.array3d(dtype=wp.float32)  # arrival times of the vehicles waiting outside


@wp.struct
class City:
    seed: wp.array(dtype=wp.int32)
    step: wp.array(dtype=wp.int32)
    start: wp.array(dtype=wp.float32)  # time of the demand at the first step, s
    closed: wp.array2d(dtype=wp.int32)  # [city, edge]


# Per-city totals, in the order of ``METRICS``.
METRICS = (
    "entered", "arrived", "travel_time", "delay", "stops", "waiting_time", "outside_time", "missed_turns",
    "dropped", "full", "walk_arrived", "walk_wait", "walk_max_wait", "refused_orders", "forced_changes",
    "crossed", "crossed_fast", "distance", "petrol", "electricity",
)  # fmt: skip
(
    M_ENTERED, M_ARRIVED, M_TRAVEL, M_DELAY, M_STOPS, M_WAIT, M_OUTSIDE, M_MISSED,
    M_DROPPED, M_FULL, M_WALKED, M_WALK_WAIT, M_WALK_MAX, M_REFUSED, M_FORCED,
    M_CROSSED, M_CROSSED_FAST, M_DISTANCE, M_PETROL, M_ELECTRICITY,
) = range(len(METRICS))  # fmt: skip
WAIT_BIN = 5.0  # s
WAIT_BINS = 120
MAX_OUTSIDE = 2048  # vehicles waiting before one entry, the next ones are counted as dropped
ENTRANCE = 8.0  # m, where a loop goes when the street is too short for it
TOLERANCE = 5 / 3.6  # m/s over the limit before a passage counts as fast, the margin of French speed cameras
