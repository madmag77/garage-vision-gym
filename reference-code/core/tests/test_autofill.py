from gymcore.autofill import next_weight


def test_same_set_number_as_last_session():
    last = [60.0, 80.0, 100.0]
    assert next_weight(last, []) == 60.0
    assert next_weight(last, [60.0]) == 80.0
    assert next_weight(last, [60.0, 80.0]) == 100.0


def test_beyond_last_sessions_count_repeat_its_last_weight():
    assert next_weight([60.0, 80.0, 100.0], [60.0, 80.0, 100.0]) == 100.0
    assert next_weight([60.0, 80.0, 100.0], [60.0, 80.0, 100.0, 100.0, 90.0]) == 100.0


def test_auto_filled_weights_today_do_not_change_the_plan():
    assert next_weight([60.0, 80.0], [65.0]) == 80.0  # set 1's 65 was not given today: set 2 follows last session


def test_a_weight_given_today_stays_for_the_later_sets():
    # 2026-11-26: squats said at 40, then 70; sets 3 and 4 took last session's 60 and the lifter wanted 70
    assert next_weight([40.0, 50.0, 60.0, 60.0], [40.0, 70.0], given=70.0) == 70.0
    assert next_weight([40.0, 50.0, 60.0, 60.0], [40.0, 70.0, 70.0], given=70.0) == 70.0
    assert next_weight([], [], given=0.0) == 0.0  # bodyweight is a weight too


def test_unknown_weights_fall_back_to_the_nearest_earlier_known_one():
    assert next_weight([60.0, None, 100.0], [60.0]) == 60.0


def test_no_history_repeats_todays_previous_set():
    assert next_weight([], []) is None
    assert next_weight([], [40.0]) == 40.0
    assert next_weight([], [40.0, None]) == 40.0
    assert next_weight([None], []) is None
