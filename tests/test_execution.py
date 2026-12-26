from simbici.execution import grade, interval_score, workout_score


def test_on_target_scores_full_marks():
    r = interval_score([200] * 60, [200] * 60)
    assert r == {"score": 100, "in_range": 100}


def test_pedal_noise_is_smoothed_and_a_slow_start_let_off():
    noisy = [185, 215] * 30                       # +-7.5 % each second, right on average
    assert interval_score(noisy, [200] * 60)["in_range"] == 100
    late = [120] * 4 + [200] * 56                 # the legs take a few seconds
    assert interval_score(late, [200] * 60)["in_range"] == 100


def test_off_target_scores_low():
    r = interval_score([150] * 60, [200] * 60)    # 25 % under: out of range, no accuracy
    assert r["in_range"] == 0 and r["score"] == 0
    half = interval_score([200] * 30 + [160] * 30, [200] * 60)
    assert 40 < half["score"] < 80


def test_easy_targets_get_a_watt_floor():
    assert interval_score([110] * 30, [100] * 30)["in_range"] == 100     # 10 W off a 100 W target


def test_free_ride_has_no_score():
    assert interval_score([200] * 30, [None] * 30) is None


def test_workout_score_weights_the_hard_minutes():
    iv = [{"score": 100, "in_range": 100, "duration_s": 300, "target_w": 300},
          {"score": 40, "in_range": 40, "duration_s": 300, "target_w": 100},
          {"score": None, "in_range": None, "duration_s": 600, "target_w": None}]
    s = workout_score(iv)
    assert s == {"score": 85, "in_range": 85}
    assert workout_score([]) is None


def test_grade_words():
    assert [grade(x) for x in (95, 80, 60, 30, None)] == ["excellent", "good", "fair", "hard", None]
