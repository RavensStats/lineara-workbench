"""Property tests (Hypothesis): rules that must hold for every input, not just the examples.

* box_edits: undoing a batch's steps, newest first, puts every box back as it was.
* box_matching: each box lands in exactly one cluster, a cluster has at most one box per
  version, and overlap (IoU) is symmetric and between 0 and 1.
* corpus_search.parse: one entry per sign in the query, `*` matches anything, and any other
  input is either parsed or refused with BadQuery, never another error.
"""

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from backend.app import box_matching, corpus_search
from backend.app.box_edits import EditError, plan, plan_revert, same, state
from backend.app.model.box_set import AddBox, DeleteBox, UpdateBox

SETTINGS = settings(max_examples=100, deadline=None, suppress_health_check=[HealthCheck.too_slow])
SIGNS = ["AB01", "AB02", "AB08", "AB81", "A707"]


def known_sign(sign):
    return sign if sign in SIGNS else None


coordinate = st.floats(min_value=0.0, max_value=0.8, allow_nan=False)
side = st.floats(min_value=0.01, max_value=0.2, allow_nan=False)
boxes = st.fixed_dictionaries({"x": coordinate, "y": coordinate, "w": side, "h": side})
sign = st.one_of(st.none(), st.sampled_from(SIGNS))
marks = st.fixed_dictionaries(
    {
        "certainty": st.sampled_from(["certain", "uncertain", "illegible"]),
        "damage": st.sampled_from(["none", "partial", "restored"]),
        "word_end": st.booleans(),
    }
)


@st.composite
def copies_and_batches(draw):
    ids = draw(st.lists(st.integers(1, 50), min_size=1, max_size=6, unique=True))
    current = {box_id: state(draw(boxes), draw(sign), marks=draw(marks)) for box_id in ids}
    changes, alive = [], set(ids)
    for _ in range(draw(st.integers(1, 8))):
        kind = draw(st.sampled_from(["update", "delete", "add"] if alive else ["add"]))
        if kind == "add":
            changes.append(AddBox(op="add", box=draw(boxes), sign=draw(sign)))
            continue
        box_id = draw(st.sampled_from(sorted(alive)))
        if kind == "delete":
            changes.append(DeleteBox(op="delete", box_id=box_id))
            alive.discard(box_id)
            continue
        fields = draw(st.sets(st.sampled_from(["box", "sign", "marks"]), min_size=1))
        values = {"box": draw(boxes), "sign": draw(sign), "marks": draw(marks)}
        changes.append(UpdateBox(op="update", box_id=box_id, **{f: values[f] for f in fields}))
    return current, changes


@SETTINGS
@given(copies_and_batches())
def test_undoing_a_batch_newest_first_restores_every_box(case):
    original, changes = case
    steps = plan(changes, original, known_sign)
    boxes = {box_id: dict(value) for box_id, value in original.items()}
    log = []
    next_id = 1000
    for number, step in enumerate(steps, start=1):
        if step.box_id is None:  # an added box gets its id when written
            step.box_id, next_id = next_id, next_id + 1
        boxes[step.box_id] = step.after
        log.append(
            {
                "id": number,
                "box_id": step.box_id,
                "before": step.before,
                "after": step.after,
                "reverted_by": None,
            }
        )
    for change in reversed(log):
        live = sum(not value["deleted"] for value in boxes.values())
        undo = plan_revert(change, boxes[change["box_id"]], live, known_sign)
        boxes[change["box_id"]] = undo.after
    for box_id, value in original.items():
        assert same(boxes[box_id], value), box_id
    added = set(boxes) - set(original)
    assert all(boxes[box_id]["deleted"] for box_id in added)  # undone adds are deleted boxes


@SETTINGS
@given(copies_and_batches())
def test_a_change_cannot_be_undone_twice_or_after_a_later_change(case):
    original, changes = case
    steps = [step for step in plan(changes, original, known_sign) if step.box_id is not None]
    if not steps:
        return
    step = steps[0]
    change = {
        "id": 1,
        "box_id": step.box_id,
        "before": step.before,
        "after": step.after,
        "reverted_by": 7,
    }
    try:
        plan_revert(change, step.after, 0, known_sign)
        raise AssertionError("an undone change was undone again")
    except EditError:
        pass
    later = {**step.after, "sign": "AB01" if step.after["sign"] != "AB01" else "AB02"}
    try:
        plan_revert({**change, "reverted_by": None}, later, 0, known_sign)
        raise AssertionError("a change was undone over a later one")
    except EditError:
        pass


labelled = st.fixed_dictionaries({"box": boxes, "sign": sign})
versions = st.dictionaries(
    st.sampled_from(["scholar", "model", "copy:1", "copy:2"]),
    st.lists(labelled, max_size=6),
    min_size=1,
)


@SETTINGS
@given(versions)
def test_every_box_is_in_exactly_one_cluster_with_one_box_per_version(found):
    clusters = box_matching.cluster(found)
    placed = [(key, id(box)) for item in clusters for key, box in item.members.items()]
    expected = [(key, id(box)) for key, items in found.items() for box in items]
    assert sorted(placed) == sorted(expected)
    assert all(len(item.members) == len(set(item.members)) for item in clusters)


@SETTINGS
@given(boxes, boxes)
def test_overlap_is_symmetric_and_bounded(a, b):
    assert abs(box_matching.iou(a, b) - box_matching.iou(b, a)) < 1e-12
    assert 0.0 <= box_matching.iou(a, b) <= 1.0 + 1e-12
    assert abs(box_matching.iou(a, a) - 1.0) < 1e-9


token = st.one_of(st.just("*"), st.sampled_from(SIGNS + ["KU", "RO", "ku", "AB1", "KU|RO"]))


@SETTINGS
@given(
    st.lists(token, min_size=1, max_size=corpus_search.MAX_SIGNS),
    st.sampled_from(["-", " ", " - "]),
)
def test_a_query_has_one_entry_per_sign_and_star_matches_anything(tokens, separator):
    parsed = corpus_search.parse(separator.join(tokens))
    assert len(parsed) == len(tokens)
    for wanted, written in zip(parsed, tokens):
        assert (wanted is None) == (written == "*")
        if wanted is not None:
            assert all(option.lower() in wanted for option in written.split("|"))


@SETTINGS
@given(st.text(max_size=200))
def test_any_text_is_parsed_or_refused_cleanly(text):
    try:
        corpus_search.parse(text)
    except corpus_search.BadQuery:
        pass
