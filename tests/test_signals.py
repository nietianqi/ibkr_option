from ibkr_option_bot.signals import iv_rank, pct_change, simple_moving_average


def test_sma_basic_average():
    assert simple_moving_average([1, 2, 3, 4, 5], 5) == 3.0


def test_sma_uses_only_the_last_period_values():
    # 10 values; MA3 should average the last three (8, 9, 10).
    assert simple_moving_average(list(range(1, 11)), 3) == 9.0


def test_sma_returns_none_when_not_enough_history():
    assert simple_moving_average([1, 2], 5) is None


def test_sma_rejects_nonpositive_period():
    assert simple_moving_average([1, 2, 3], 0) is None


def test_sma_ignores_none_and_nonfinite_values():
    # Only finite numbers should count; the window is the last `period` finite values.
    assert simple_moving_average([1, None, 2, float("nan"), 3], 3) == 2.0


def test_iv_rank_midpoint():
    assert iv_rank([0.10, 0.20, 0.30], 0.20) == 50.0


def test_iv_rank_at_high():
    assert iv_rank([0.10, 0.30], 0.30) == 100.0


def test_iv_rank_clamped_to_range():
    # Current above the historical max clamps to 100, below min clamps to 0.
    assert iv_rank([0.10, 0.30], 0.40) == 100.0
    assert iv_rank([0.10, 0.30], 0.05) == 0.0


def test_iv_rank_none_when_range_degenerate():
    assert iv_rank([0.20, 0.20, 0.20], 0.20) is None


def test_iv_rank_none_when_empty():
    assert iv_rank([], 0.20) is None


def test_pct_change_positive():
    assert pct_change(22.0, 20.0) == 10.0


def test_pct_change_handles_zero_or_missing_previous():
    assert pct_change(22.0, 0.0) is None
    assert pct_change(22.0, None) is None
    assert pct_change(None, 20.0) is None
