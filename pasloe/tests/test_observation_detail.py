from sqlalchemy import UniqueConstraint

from pasloe.domains.observations import ObservationDetail


def test_observation_unique_constraint_includes_state() -> None:
    constraints = [
        c
        for c in ObservationDetail.__table__.constraints
        if isinstance(c, UniqueConstraint)
    ]

    assert any(
        tuple(column.name for column in constraint.columns)
        == ("job_id", "analyzer_name", "state")
        for constraint in constraints
    )
