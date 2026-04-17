from trenni.pod_manager import PodManager
from trenni.state import JobState


def test_coordinator_env_uses_job_target_repo() -> None:
    manager = PodManager(
        pasloe_url="http://pasloe:8080",
        trenni_url="http://trenni:9090",
        coordinator_image="coordinator:dev",
        agent_image="runner:dev",
    )
    job = JobState(
        job_id="job-1",
        task_id="task-1",
        role="worker",
        bundle_url="git@example.com/bundle.git",
        target_repo="git@example.com/target.git",
        goal="do work",
    )

    env = manager._coordinator_env(job)

    assert env["BUNDLE_REPO"] == "git@example.com/bundle.git"
    assert env["TARGET_REPO"] == "git@example.com/target.git"
