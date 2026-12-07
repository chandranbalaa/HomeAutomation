from collections import Counter
from itertools import combinations
from math import ceil
import random



def _pair_partnership_edges(edges, rng):
    """Pair every edge with a disjoint edge, retrying randomized orderings."""
    for _ in range(500):
        remaining = list(edges)
        rng.shuffle(remaining)
        paired = []
        failed = False

        while remaining:
            edge = remaining.pop()

            candidates = [
                index
                for index, other in enumerate(remaining)
                if not (set(edge) & set(other))
            ]

            if not candidates:
                failed = True
                break

            chosen_index = rng.choice(candidates)
            other = remaining.pop(chosen_index)
            paired.append((edge, other))

        if not failed:
            return paired

    raise RuntimeError(
        "Unable to pair all partnerships into valid doubles matches."
    )


def _schedule_americano_partnership_rounds(players, court_count, rng):
    """Schedule complete partnership rotations in parallel rounds.

    For player counts divisible by four, every player partners with every
    other player exactly once. Each round uses every player exactly once.
    """
    rotation = list(players)
    rng.shuffle(rotation)

    scheduled = []
    round_number = 1

    for _ in range(len(rotation) - 1):
        partnerships = [
            (rotation[index], rotation[-1 - index])
            for index in range(len(rotation) // 2)
        ]
        rng.shuffle(partnerships)

        round_matches = []
        for index in range(0, len(partnerships), 2):
            pair_a = partnerships[index]
            pair_b = partnerships[index + 1]

            if rng.random() < 0.5:
                pair_a, pair_b = pair_b, pair_a

            round_matches.append({
                "player_a1": pair_a[0],
                "player_a2": pair_a[1],
                "player_b1": pair_b[0],
                "player_b2": pair_b[1],
            })

        # If fewer courts are configured than available matches, split
        # this partnership round into consecutive court batches.
        for start in range(0, len(round_matches), court_count):
            batch = round_matches[start:start + court_count]

            for court_number, match in enumerate(batch, start=1):
                scheduled.append({
                    "match_number": len(scheduled) + 1,
                    "round_number": round_number,
                    "court_number": court_number,
                    **match,
                })

            round_number += 1

        # Circle-method rotation: keep the first player fixed.
        rotation = [
            rotation[0],
            rotation[-1],
            *rotation[1:-1],
        ]

    return scheduled



def _balanced_small_standard_partnership_pairs(players, rng):
    """Cover every partnership with equal player appearances for 4-9 players."""
    n = len(players)
    minimum = ceil(n * (n - 1) / 4)

    step = 1
    while (4 * step) % n:
        step += 1

    match_count = ((minimum + step - 1) // step) * step
    target = 4 * match_count // n
    repeat_degree = target - (n - 1)

    rotation = list(players)
    rng.shuffle(rotation)

    if repeat_degree == 0:
        repeated = []
    elif repeat_degree == 1:
        if n % 2:
            raise RuntimeError("Odd roster cannot use repeat degree 1.")
        repeated = [
            tuple(rotation[i:i + 2])
            for i in range(0, n, 2)
        ]
    elif repeat_degree == 2:
        repeated = [
            tuple(sorted((rotation[i], rotation[(i + 1) % n])))
            for i in range(n)
        ]
    else:
        raise RuntimeError(
            f"Unsupported repeat degree {repeat_degree} for {n} players."
        )

    edges = list(combinations(players, 2)) + repeated
    paired = _pair_partnership_edges(edges, rng)

    if len(paired) != match_count:
        raise RuntimeError("Incorrect Standard Americano fixture count.")

    appearances = Counter()
    coverage = Counter()

    for a, b in paired:
        if set(a) & set(b):
            raise RuntimeError("A fixture contains a duplicate player.")
        for player in (*a, *b):
            appearances[player] += 1
        coverage[tuple(sorted(a))] += 1
        coverage[tuple(sorted(b))] += 1

    if any(appearances[p] != target for p in players):
        raise RuntimeError("Standard Americano appearances are unbalanced.")

    if any(coverage[edge] == 0 for edge in combinations(players, 2)):
        raise RuntimeError("A unique partnership was missed.")

    return paired


def generate_fixtures(
    player_ids,
    court_count=1,
    americano_schedule="all_combinations",
):
    players = list(dict.fromkeys(int(p) for p in player_ids))

    if len(players) < 4:
        raise ValueError("At least four players are required.")

    if len(players) > 16:
        raise ValueError("Americano supports a maximum of 16 players.")

    if court_count < 1:
        raise ValueError("At least one court is required.")

    valid_modes = ("standard", "all_combinations")
    if americano_schedule not in valid_modes:
        raise ValueError("Invalid Americano schedule mode.")

    rng = random.Random()
    raw_fixtures = []

    def add_fixture(pair_a, pair_b):
        raw_fixtures.append({
            "player_a1": pair_a[0],
            "player_a2": pair_a[1],
            "player_b1": pair_b[0],
            "player_b2": pair_b[1],
        })

    if (
        len(players) % 4 == 0
        and (
            americano_schedule == "all_combinations"
            or (americano_schedule == "standard" and len(players) <= 9)
        )
    ):
        fixtures = _schedule_americano_partnership_rounds(
            players, court_count, rng
        )
        validate_fixtures(players, fixtures)
        return fixtures

    if americano_schedule == "all_combinations":
        # Every unique partnership must appear at least once.
        partnerships = list(combinations(players, 2))
        leftover = None

        # An odd number of partnerships leaves one extra slot to fill.
        if len(partnerships) % 2:
            leftover = partnerships.pop(rng.randrange(len(partnerships)))

        paired = _pair_partnership_edges(partnerships, rng)

        for pair_a, pair_b in paired:
            add_fixture(pair_a, pair_b)

        if leftover is not None:
            # Repeat exactly one already-used partnership that is disjoint
            # from the leftover partnership.
            duplicate_candidates = [
                edge
                for pair_a, pair_b in paired
                for edge in (pair_a, pair_b)
                if not (set(edge) & set(leftover))
            ]

            if not duplicate_candidates:
                raise RuntimeError(
                    "Unable to complete the final All Combinations match."
                )

            add_fixture(leftover, rng.choice(duplicate_candidates))

        expected = ceil(len(players) * (len(players) - 1) / 4)
        if len(raw_fixtures) != expected:
            raise RuntimeError("All Combinations produced an incorrect match count.")

        # Explicit coverage check: every unique partnership is present.
        covered = Counter()
        for fixture in raw_fixtures:
            covered[tuple(sorted((
                fixture["player_a1"], fixture["player_a2"]
            )))] += 1
            covered[tuple(sorted((
                fixture["player_b1"], fixture["player_b2"]
            )))] += 1

        if any(covered[edge] < 1 for edge in combinations(players, 2)):
            raise RuntimeError("All Combinations missed a partnership.")

        repeated = [edge for edge, count in covered.items() if count > 1]
        expected_repeats = 1 if len(list(combinations(players, 2))) % 2 else 0

        if len(repeated) != expected_repeats:
            raise RuntimeError("Unexpected repeated partnership count.")

    elif americano_schedule == "standard" and len(players) <= 9:
        paired = _balanced_small_standard_partnership_pairs(players, rng)
        for pair_a, pair_b in paired:
            add_fixture(pair_a, pair_b)

    else:
        # Standard Americano for 10-16 players:
        # exactly 8 appearances per player, using 2N matches.
        target_appearances = 8
        total_matches = len(players) * 2

        raw_groups = None

        # Generate a balanced set of unique four-player groups.
        # Retry if a greedy choice would leave an impossible remainder.
        for _attempt in range(500):
            remaining = {p: target_appearances for p in players}
            selected_groups = []
            seen_groups = set()

            for _ in range(total_matches):
                available = [
                    p for p in players if remaining[p] > 0
                ]

                if len(available) < 4:
                    break

                candidates = [
                    group
                    for group in combinations(available, 4)
                    if group not in seen_groups
                ]

                if not candidates:
                    break

                highest_score = max(
                    sum(remaining[p] for p in group)
                    for group in candidates
                )

                best_groups = [
                    group for group in candidates
                    if sum(remaining[p] for p in group) == highest_score
                ]

                chosen_group = rng.choice(best_groups)
                selected_groups.append(chosen_group)
                seen_groups.add(chosen_group)

                for player in chosen_group:
                    remaining[player] -= 1

            if (
                len(selected_groups) == total_matches
                and all(value == 0 for value in remaining.values())
            ):
                raw_groups = selected_groups
                break

        if raw_groups is None:
            raise RuntimeError(
                "Unable to generate a balanced 8-appearance schedule."
            )

        # Within each four-player group, choose the team split that
        # minimises repeated partnerships and repeated opponents.
        partners = Counter()
        opponents = Counter()

        for group in raw_groups:
            a, b, c, d = group

            pairings = [
                (a, b, c, d),
                (a, c, b, d),
                (a, d, b, c),
            ]

            scored_pairings = []

            for p1, p2, p3, p4 in pairings:
                partner_penalty = (
                    (partners[tuple(sorted((p1, p2)))] + 1) ** 2
                    + (partners[tuple(sorted((p3, p4)))] + 1) ** 2
                )

                cross_pairs = [
                    (p1, p3), (p1, p4),
                    (p2, p3), (p2, p4),
                ]

                opponent_penalty = sum(
                    (opponents[tuple(sorted(pair))] + 1) ** 2
                    for pair in cross_pairs
                )

                score = (
                    partner_penalty * 20
                    + opponent_penalty * 3
                    + rng.random() * 0.01
                )

                scored_pairings.append(
                    (score, (p1, p2, p3, p4))
                )

            _, chosen = min(scored_pairings, key=lambda item: item[0])
            p1, p2, p3, p4 = chosen

            add_fixture((p1, p2), (p3, p4))

            partners[tuple(sorted((p1, p2)))] += 1
            partners[tuple(sorted((p3, p4)))] += 1

            for pair in (
                (p1, p3), (p1, p4),
                (p2, p3), (p2, p4),
            ):
                opponents[tuple(sorted(pair))] += 1

        appearances = Counter()
        for fixture in raw_fixtures:
            appearances[fixture["player_a1"]] += 1
            appearances[fixture["player_a2"]] += 1
            appearances[fixture["player_b1"]] += 1
            appearances[fixture["player_b2"]] += 1

        if any(
            appearances[player] != target_appearances
            for player in players
        ):
            raise RuntimeError(
                "Standard Americano must give every player exactly 8 matches."
            )

    # Reuse the safe court-batching concept without modifying the existing
    # Singles/Fixed Doubles scheduler or its callers.
    fixtures = _schedule_new_format_fixtures(
        raw_fixtures, court_count, rng, rest_fairness=True
    )

    validate_fixtures(players, fixtures)
    return fixtures


def validate_fixtures(players, fixtures):
    if not fixtures:
        raise ValueError("No fixtures generated.")

    appearances = Counter({p: 0 for p in players})

    for expected_number, match in enumerate(fixtures, start=1):
        ids = [
            match["player_a1"],
            match["player_a2"],
            match["player_b1"],
            match["player_b2"],
        ]

        if len(set(ids)) != 4:
            raise ValueError(
                f"Match {expected_number} has duplicate players."
            )

        if not set(ids).issubset(set(players)):
            raise ValueError(
                f"Match {expected_number} contains an unregistered player."
            )

        if match["match_number"] != expected_number:
            raise ValueError("Match numbering is not sequential.")

        for player_id in ids:
            appearances[player_id] += 1

    counts = list(appearances.values())

    if max(counts) - min(counts) > 1:
        raise ValueError("Player participation is not balanced.")

    if sum(counts) != len(fixtures) * 4:
        raise ValueError("Player appearance total is incorrect.")

    return {
        "match_count": len(fixtures),
        "appearances": dict(appearances),
        "validated": True,
    }




def _schedule_new_format_fixtures(
    raw_fixtures, court_count, rng, rest_fairness=True
):
    """
    Schedule complete fixtures using bounded, constraint-based graph
    colouring. Each colour represents one round.

    The input matches are never changed. A player may appear at most once
    per round, and each round is limited by the effective court count.
    """
    from collections import Counter, defaultdict
    import random

    pending = list(raw_fixtures)
    if not pending:
        return []

    def players_in(item):
        return {
            item["player_a1"],
            item["player_a2"],
            item["player_b1"],
            item["player_b2"],
        }

    player_sets = [players_in(item) for item in pending]
    all_players = sorted(set().union(*player_sets))

    match_size = min(len(group) for group in player_sets)
    effective_courts = min(
        court_count,
        len(all_players) // match_size,
    )

    if effective_courts < 1:
        raise ValueError("Not enough players to schedule a match.")

    # Keep the existing greedy scheduler as a guaranteed valid fallback.
    def quality(fixtures):
        sizes = Counter(item["round_number"] for item in fixtures).values()
        return (
            -len(sizes),
            tuple(sorted(sizes, reverse=True)),
        )

    fallback = _schedule_new_format_fixtures_greedy(
        pending, effective_courts, rng, rest_fairness
    )

    for seed in range(12):
        candidate = _schedule_new_format_fixtures_greedy(
            pending,
            effective_courts,
            random.Random(seed),
            rest_fairness,
        )
        if quality(candidate) > quality(fallback):
            fallback = candidate

    # Compact bit positions make player-conflict checks inexpensive.
    player_bit = {
        player: 1 << index
        for index, player in enumerate(all_players)
    }

    masks = []
    for group in player_sets:
        mask = 0
        for player in group:
            mask |= player_bit[player]
        masks.append(mask)

    match_count = len(pending)
    player_count = len(all_players)

    # Number of fixtures in which each player participates.
    player_match_counts = [0] * player_count
    for mask in masks:
        bits = mask
        while bits:
            bit = bits & -bits
            player_match_counts[bit.bit_length() - 1] += 1
            bits ^= bit

    lower_bound = max(
        (match_count + effective_courts - 1) // effective_courts,
        max(player_match_counts),
    )

    fallback_rounds = len({
        item["round_number"] for item in fallback
    })

    if lower_bound >= fallback_rounds:
        return fallback

    # Conflict degree is used as a tie-breaker after minimum remaining
    # values (the match with the fewest legal rounds is selected first).
    player_matches = defaultdict(list)
    for index, mask in enumerate(masks):
        bits = mask
        while bits:
            bit = bits & -bits
            player_matches[bit].append(index)
            bits ^= bit

    degrees = [0] * match_count
    for indexes in player_matches.values():
        degree = len(indexes) - 1
        for index in indexes:
            degrees[index] += degree

    # A separate budget for each target prevents one difficult target
    # from preventing attempts at larger, potentially feasible targets.
    node_limit_per_target = 150000
    solution = None

    for target_rounds in range(lower_bound, fallback_rounds):
        assigned = [-1] * match_count
        round_masks = [0] * target_rounds
        round_sizes = [0] * target_rounds

        remaining_player_counts = player_match_counts.copy()
        nodes = 0
        aborted = False

        def search(remaining):
            nonlocal nodes, aborted

            nodes += 1
            if nodes > node_limit_per_target:
                aborted = True
                return False

            if remaining == 0:
                return True

            # Every remaining match must fit into a free court slot.
            free_slots = sum(
                effective_courts - size
                for size in round_sizes
            )
            if remaining > free_slots:
                return False

            # Necessary feasibility check: each player's remaining
            # appearances must fit into rounds in which they are absent.
            for player_index in range(player_count):
                needed = remaining_player_counts[player_index]
                if not needed:
                    continue

                bit = 1 << player_index
                available_rounds = sum(
                    1 for mask in round_masks if not (mask & bit)
                )
                if needed > available_rounds:
                    return False

            # Minimum-remaining-values selection with DSATUR tie-breaks.
            best_index = None
            best_legal = None
            best_key = None

            for index, mask in enumerate(masks):
                if assigned[index] != -1:
                    continue

                legal = [
                    colour
                    for colour in range(target_rounds)
                    if (
                        round_sizes[colour] < effective_courts
                        and not (round_masks[colour] & mask)
                    )
                ]

                if not legal:
                    return False

                saturation = 0
                neighbour_colours = set()

                bits = mask
                while bits:
                    bit = bits & -bits
                    player_index = bit.bit_length() - 1

                    # A round is saturated for this match if it already
                    # contains one of this match's players.
                    for colour, round_mask in enumerate(round_masks):
                        if round_mask & bit:
                            neighbour_colours.add(colour)

                    bits ^= bit

                saturation = len(neighbour_colours)

                key = (
                    len(legal),
                    -saturation,
                    -degrees[index],
                )

                if best_key is None or key < best_key:
                    best_key = key
                    best_index = index
                    best_legal = legal

                    if len(legal) == 1:
                        break

            index = best_index
            mask = masks[index]

            # Try fuller rounds first. Round labels are interchangeable,
            # so only the first empty round is considered.
            occupied = [
                colour for colour in best_legal
                if round_sizes[colour] > 0
            ]
            occupied.sort(
                key=lambda colour: round_sizes[colour],
                reverse=True,
            )

            empty = [
                colour for colour in best_legal
                if round_sizes[colour] == 0
            ]
            if empty:
                occupied.append(empty[0])

            bits = mask
            player_indexes = []
            while bits:
                bit = bits & -bits
                player_indexes.append(bit.bit_length() - 1)
                bits ^= bit

            for colour in occupied:
                assigned[index] = colour
                round_masks[colour] |= mask
                round_sizes[colour] += 1

                for player_index in player_indexes:
                    remaining_player_counts[player_index] -= 1

                if search(remaining - 1):
                    return True

                for player_index in player_indexes:
                    remaining_player_counts[player_index] += 1

                round_sizes[colour] -= 1
                round_masks[colour] ^= mask
                assigned[index] = -1

                if aborted:
                    return False

            return False

        if search(match_count):
            solution = assigned.copy()
            break

        # If this target exceeded its budget, continue with the next
        # target instead of abandoning optimisation entirely.

    if solution is None:
        return fallback

    rounds = defaultdict(list)
    for index, colour in enumerate(solution):
        rounds[colour].append(pending[index])

    scheduled = []
    for round_number, colour in enumerate(sorted(rounds), start=1):
        matches = rounds[colour]
        rng.shuffle(matches)

        for court_number, item in enumerate(matches, start=1):
            scheduled.append({
                "match_number": len(scheduled) + 1,
                "round_number": round_number,
                "court_number": court_number,
                "player_a1": item["player_a1"],
                "player_a2": item["player_a2"],
                "player_b1": item["player_b1"],
                "player_b2": item["player_b2"],
            })

    return scheduled


def _schedule_new_format_fixtures_greedy(
    raw_fixtures, court_count, rng, rest_fairness=True
):
    """Original greedy allocator retained as a safe fallback."""
    from functools import lru_cache

    pending = list(raw_fixtures)
    scheduled = []
    previous_players = set()
    round_number = 1

    def players_in(item):
        return {
            item["player_a1"],
            item["player_a2"],
            item["player_b1"],
            item["player_b2"],
        }

    while pending:
        player_sets = [players_in(item) for item in pending]
        all_players = set().union(*player_sets)
        match_size = min(len(group) for group in player_sets)
        max_batch = min(court_count, len(all_players) // match_size)

        order = list(range(len(pending)))
        rng.shuffle(order)

        if rest_fairness:
            order.sort(
                key=lambda index: len(
                    player_sets[index] & previous_players
                )
            )

        # Map arbitrary player IDs to compact bit positions.
        player_ids = sorted(all_players)
        player_bits = {
            player: 1 << index
            for index, player in enumerate(player_ids)
        }

        masks = []
        for index in order:
            mask = 0
            for player in player_sets[index]:
                mask |= player_bits[player]
            masks.append(mask)

        selected = None

        for target in range(max_batch, 0, -1):

            @lru_cache(maxsize=None)
            def search(start, used_mask, slots):
                if slots == 0:
                    return ()

                if len(masks) - start < slots:
                    return None

                for index in range(start, len(masks)):
                    mask = masks[index]
                    if mask & used_mask:
                        continue

                    remainder = search(
                        index + 1,
                        used_mask | mask,
                        slots - 1,
                    )

                    if remainder is not None:
                        return (index,) + remainder

                return None

            result = search(0, 0, target)
            if result is not None:
                selected = [order[index] for index in result]
                break

        if not selected:
            raise RuntimeError("Unable to schedule remaining fixtures.")

        selected_set = set(selected)
        batch_players = set()

        for court_number, pending_index in enumerate(selected, start=1):
            item = pending[pending_index]
            batch_players.update(players_in(item))

            scheduled.append({
                "match_number": len(scheduled) + 1,
                "round_number": round_number,
                "court_number": court_number,
                "player_a1": item["player_a1"],
                "player_a2": item["player_a2"],
                "player_b1": item["player_b1"],
                "player_b2": item["player_b2"],
            })

        pending = [
            item for index, item in enumerate(pending)
            if index not in selected_set
        ]

        previous_players = batch_players
        round_number += 1

    return scheduled

def generate_singles_fixtures(
    player_ids,
    court_count=1,
    revenge_round=False,
    rest_fairness=True,
):
    players = list(dict.fromkeys(int(p) for p in player_ids))

    if len(players) < 2:
        raise ValueError("At least two players are required.")

    if court_count < 1 or court_count > 4:
        raise ValueError("Court count must be between 1 and 4.")

    rng = random.Random()
    pairings = list(combinations(players, 2))
    rng.shuffle(pairings)

    if revenge_round:
        revenge = list(pairings)
        rng.shuffle(revenge)
        pairings.extend(revenge)

    raw = [
        {
            "player_a1": a,
            "player_a2": a,
            "player_b1": b,
            "player_b2": b,
            "b_player": b,
        }
        for a, b in pairings
    ]

    fixtures = _schedule_new_format_fixtures_round_based(
        raw, court_count, rng, rest_fairness
    )

    for fixture in fixtures:
        fixture.pop("b_player", None)

    appearances = Counter()
    for fixture in fixtures:
        appearances[fixture["player_a1"]] += 1
        appearances[fixture["player_b1"]] += 1

    if revenge_round and len(fixtures) != len(players) * (len(players) - 1):
        raise RuntimeError("Singles revenge fixture count is incorrect.")

    if not revenge_round and len(fixtures) != len(players) * (len(players) - 1) // 2:
        raise RuntimeError("Singles fixture count is incorrect.")

    return fixtures


def generate_fixed_doubles_fixtures(
    player_ids,
    court_count=1,
    revenge_round=False,
    rest_fairness=True,
):
    players = list(dict.fromkeys(int(p) for p in player_ids))

    if len(players) < 4 or len(players) % 2:
        raise ValueError(
            "Fixed Doubles requires an even number of at least four players."
        )

    if court_count < 1 or court_count > 4:
        raise ValueError("Court count must be between 1 and 4.")

    rng = random.Random()
    rng.shuffle(players)

    teams = [
        (players[index], players[index + 1])
        for index in range(0, len(players), 2)
    ]

    matchups = list(combinations(teams, 2))
    rng.shuffle(matchups)

    if revenge_round:
        revenge = list(matchups)
        rng.shuffle(revenge)
        matchups.extend(revenge)

    raw = []
    for team_a, team_b in matchups:
        raw.append({
            "player_a1": team_a[0],
            "player_a2": team_a[1],
            "player_b1": team_b[0],
            "player_b2": team_b[1],
            "b_player": team_b[0],
        })

    fixtures = _schedule_new_format_fixtures_round_based(
        raw, court_count, rng, rest_fairness
    )

    for fixture in fixtures:
        fixture.pop("b_player", None)

    expected = len(teams) * (len(teams) - 1) // 2
    if revenge_round:
        expected *= 2

    if len(fixtures) != expected:
        raise RuntimeError("Fixed Doubles fixture count is incorrect.")

    return fixtures


def _schedule_new_format_fixtures_round_based(
    raw_fixtures,
    court_count,
    rng,
    rest_fairness=True,
    node_limit_per_target=2000000,
    diagnostics=None,
):
    """
    Experimental exact-cover scheduler.

    Finds the smallest feasible number of rounds by grouping compatible
    fixtures into legal rounds. Falls back to the existing greedy scheduler
    if no solution is found within the search budget.
    """
    from collections import defaultdict
    from math import ceil

    pending = list(raw_fixtures)
    if not pending:
        return []

    def players_in(item):
        return {
            item["player_a1"],
            item["player_a2"],
            item["player_b1"],
            item["player_b2"],
        }

    player_sets = [players_in(item) for item in pending]
    all_players = sorted(set().union(*player_sets))
    match_size = min(len(group) for group in player_sets)
    effective_courts = min(court_count, len(all_players) // match_size)

    if effective_courts < 1:
        raise ValueError("Not enough players to schedule a match.")

    fallback = _schedule_new_format_fixtures_greedy(
        pending, effective_courts, rng, rest_fairness
    )
    fallback_rounds = max(item["round_number"] for item in fallback)

    if diagnostics is not None:
        diagnostics.clear()

    player_index = {
        player: index for index, player in enumerate(all_players)
    }
    player_bits = {
        player: 1 << index for player, index in player_index.items()
    }

    fixture_player_masks = []
    player_fixture_masks = [0] * len(all_players)
    player_match_counts = [0] * len(all_players)

    for fixture_index, group in enumerate(player_sets):
        mask = 0
        for player in group:
            mask |= player_bits[player]
            index = player_index[player]
            player_fixture_masks[index] |= 1 << fixture_index
            player_match_counts[index] += 1
        fixture_player_masks.append(mask)

    # Generate all legal simultaneous rounds.
    groups_by_match = [[] for _ in pending]
    group_masks = []

    for size in range(1, effective_courts + 1):
        for indexes in combinations(range(len(pending)), size):
            players_used = 0
            valid = True

            for index in indexes:
                if players_used & fixture_player_masks[index]:
                    valid = False
                    break
                players_used |= fixture_player_masks[index]

            if not valid:
                continue

            match_mask = sum(1 << index for index in indexes)
            group_id = len(group_masks)
            group_masks.append((match_mask, indexes, size))

            for index in indexes:
                groups_by_match[index].append(group_id)

    for options in groups_by_match:
        options.sort(
            key=lambda group_id: group_masks[group_id][2],
            reverse=True,
        )

    match_count = len(pending)
    all_matches = (1 << match_count) - 1

    lower_bound = max(
        ceil(match_count / effective_courts),
        max(player_match_counts),
    )

    # Search targets in increasing order. The first feasible target
    # gives the minimum round count. Within that target, optimise the
    # sorted round-size distribution.
    for target_rounds in range(lower_bound, fallback_rounds + 1):
        nodes = 0
        failed = set()
        chosen = []
        best_solution = None
        best_quality = None
        budget_exhausted = False

        def search(remaining, rounds_left):
            nonlocal nodes, best_solution, best_quality, budget_exhausted

            if budget_exhausted:
                return False

            nodes += 1
            if nodes > node_limit_per_target:
                budget_exhausted = True
                return False

            if remaining == 0:
                if rounds_left == 0:
                    quality = tuple(sorted(
                        (len(group) for group in chosen),
                        reverse=True,
                    ))
                    if best_quality is None or quality > best_quality:
                        best_quality = quality
                        best_solution = [list(group) for group in chosen]
                    return True
                return False

            remaining_count = remaining.bit_count()

            if (
                rounds_left <= 0
                or remaining_count < rounds_left
                or remaining_count > effective_courts * rounds_left
            ):
                return False

            for player_mask in player_fixture_masks:
                if (remaining & player_mask).bit_count() > rounds_left:
                    return False

            # Optimistic upper bound: assume all remaining rounds can
            # be filled as fully as possible. If even this cannot beat
            # the best solution, this branch needs no further search.
            if best_quality is not None:
                future_sizes = [1] * rounds_left
                extra = remaining_count - rounds_left

                for index in range(rounds_left):
                    addition = min(effective_courts - 1, extra)
                    future_sizes[index] += addition
                    extra -= addition
                    if extra == 0:
                        break

                upper_bound = tuple(sorted(
                    [len(group) for group in chosen] + future_sizes,
                    reverse=True,
                ))

                if upper_bound <= best_quality:
                    return True

            state = (remaining, rounds_left)
            if state in failed:
                return False

            # MRV: select the remaining fixture with the fewest
            # currently usable legal-round combinations.
            best_options = None
            bits = remaining

            while bits:
                bit = bits & -bits
                index = bit.bit_length() - 1
                bits ^= bit

                options = []
                for group_id in groups_by_match[index]:
                    group_mask, _indexes, _size = group_masks[group_id]
                    if group_mask & remaining == group_mask:
                        options.append(group_id)

                if not options:
                    failed.add(state)
                    return False

                if best_options is None or len(options) < len(best_options):
                    best_options = options
                    if len(options) == 1:
                        break

            best_options.sort(
                key=lambda group_id: group_masks[group_id][2],
                reverse=True,
            )

            any_feasible = False

            for group_id in best_options:
                group_mask, indexes, _size = group_masks[group_id]
                chosen.append(indexes)

                branch_feasible = search(
                    remaining ^ group_mask,
                    rounds_left - 1,
                )

                chosen.pop()

                if branch_feasible:
                    any_feasible = True

                if budget_exhausted:
                    break

            if not any_feasible and not budget_exhausted:
                failed.add(state)

            return any_feasible

        search(all_matches, target_rounds)
        found = best_solution is not None

        if diagnostics is not None:
            diagnostics.append({
                "target_rounds": target_rounds,
                "status": (
                    "FEASIBLE; OPTIMISATION BUDGET EXHAUSTED"
                    if found and budget_exhausted
                    else "FEASIBLE; BEST DISTRIBUTION FOUND"
                    if found
                    else "BUDGET EXHAUSTED"
                    if budget_exhausted
                    else "PROVEN INFEASIBLE"
                ),
                "nodes": nodes,
                "round_sizes": (
                    list(best_quality) if best_quality is not None else []
                ),
            })

        if found:
            scheduled = []

            for round_number, indexes in enumerate(best_solution, start=1):
                matches = [pending[index] for index in indexes]
                rng.shuffle(matches)

                for court_number, item in enumerate(matches, start=1):
                    scheduled.append({
                        "match_number": len(scheduled) + 1,
                        "round_number": round_number,
                        "court_number": court_number,
                        "player_a1": item["player_a1"],
                        "player_a2": item["player_a2"],
                        "player_b1": item["player_b1"],
                        "player_b2": item["player_b2"],
                    })

            return scheduled

        # An exhausted search cannot prove this target infeasible.
        # Do not claim a larger target is optimal.
        if budget_exhausted:
            break

    return fallback
