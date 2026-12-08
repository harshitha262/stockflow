from app.allocator import allocate


def test_single_shipment_beats_nearest():
    result = allocate({'A': 1, 'B': 1, 'C': 1}, {'W1': {'A': 1, 'B': 1}, 'S7': {'C': 1}, 'W2': {'A': 1, 'B': 1, 'C': 1}}, {'W1': 10, 'S7': 5, 'W2': 40})
    assert result['status'] == 'OPTIMAL'
    assert result['objective'] == (1, 40)


def test_capacity_and_distance():
    result = allocate({'A': 3}, {'a': {'A': 2}, 'b': {'A': 2}, 'c': {'A': 2}}, {'a': 1, 'b': 2, 'c': 3})
    assert result['objective'] == (2, 3)
    assert sum(q for _, _, q in result['plan']) == 3


def test_infeasible():
    assert allocate({'A': 3}, {'a': {'A': 2}}, {'a': 1})['status'] == 'INFEASIBLE'


def test_budget_fallback():
    result = allocate({'A': 1}, {'a': {'A': 1}}, {'a': 1}, budget=0)
    assert result['status'] == 'BEST_KNOWN'
    assert result['plan'] == [('a', 'A', 1)]
