import asyncio
import json
from contextlib import AsyncExitStack
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from nix_fast_build.build import Job, JobQueue, StopTask
from nix_fast_build.options import Options
from nix_fast_build.upload import UploadItem, UploadQueue
from nix_fast_build.workers import run_builds, run_evaluation

if TYPE_CHECKING:
    from nix_fast_build.results import Result


class FakeEvalProc:
    def __init__(self, jobs: list[dict[str, Any]]) -> None:
        self.stdout = self._lines(jobs)

    @staticmethod
    async def _lines(jobs: list[dict[str, Any]]) -> Any:
        for job in jobs:
            yield (json.dumps(job) + "\n").encode()

    async def wait(self) -> int:
        return 0


JOB = {
    "attr": "foo",
    "drvPath": "/nix/store/aaa-foo.drv",
    "outputs": {"out": "/nix/store/aaa-foo"},
    "system": "x86_64-linux",
    "cacheStatus": "local",
}


def _eval(opts: Options, job: dict[str, Any] = JOB) -> tuple[JobQueue, UploadQueue]:
    build_queue: JobQueue = JobQueue()
    upload_queue: UploadQueue = UploadQueue()
    result_queue: asyncio.Queue[Result | None] = asyncio.Queue()
    asyncio.run(
        run_evaluation(
            FakeEvalProc([job]),  # type: ignore[arg-type]
            build_queue,
            [upload_queue],
            result_queue,
            opts,
        )
    )
    return build_queue, upload_queue


def test_local_cache_status_skips_build() -> None:
    build_queue, upload_queue = _eval(Options(systems={"x86_64-linux"}))
    assert build_queue.qsize() == 0
    assert upload_queue.qsize() == 1


def test_local_cache_status_builds_when_out_link_requested() -> None:
    build_queue, _ = _eval(Options(systems={"x86_64-linux"}, out_link="result"))
    assert build_queue.qsize() == 1


def test_eval_result_reports_outputs_and_drv_path() -> None:
    result_queue: asyncio.Queue[Result | None] = asyncio.Queue()
    asyncio.run(
        run_evaluation(
            FakeEvalProc([{**JOB, "cacheStatus": "cached"}]),  # type: ignore[arg-type]
            JobQueue(),
            [],
            result_queue,
            Options(systems={"x86_64-linux"}),
        )
    )
    result = result_queue.get_nowait()
    assert result is not None
    data = result.as_dict()
    assert data["type"] == "EVAL"
    assert data["outputs"] == {"out": "/nix/store/aaa-foo"}
    assert data["drvPath"] == "/nix/store/aaa-foo.drv"
    assert data["cacheStatus"] == "cached"


UNSUPPORTED_JOB = {
    "attr": "bar",
    "error": "error: Package bar-1.0 in /x is not available on the requested "
    'hostPlatform:\n  hostPlatform.system = "x86_64-linux"',
}


def _eval_error(opts: Options) -> "Result":
    result_queue: asyncio.Queue[Result | None] = asyncio.Queue()
    asyncio.run(
        run_evaluation(
            FakeEvalProc([UNSUPPORTED_JOB]),  # type: ignore[arg-type]
            JobQueue(),
            [],
            result_queue,
            opts,
        )
    )
    result = result_queue.get_nowait()
    assert result is not None
    return result


def test_unsupported_platform_fails_by_default() -> None:
    opts = Options(fail_fast=True)
    result = _eval_error(opts)
    assert not result.success
    assert not result.skipped
    assert opts.should_stop


def test_skip_unsupported_reports_skipped() -> None:
    opts = Options(fail_fast=True, skip_unsupported=True)
    result = _eval_error(opts)
    assert result.success
    assert result.as_dict()["skipped"] is True
    assert not opts.should_stop


@pytest.mark.parametrize(
    ("answer", "skip"), [(False, True), (True, False), (None, False)]
)
def test_upload_filter_answer_marks_upload_and_build(
    answer: bool | None, skip: bool
) -> None:
    # None: no --upload-filter, nix-eval-jobs sends no extraValue
    job = JOB if answer is None else {**JOB, "extraValue": {"upload": answer}}
    build_queue, upload_queue = _eval(
        Options(systems={"x86_64-linux"}, out_link="result"), job
    )
    item = upload_queue.get_nowait()
    assert isinstance(item, UploadItem)
    assert item.skip is skip
    queued = build_queue.get_nowait()
    assert isinstance(queued, Job)
    assert queued.skip_upload is skip


def test_filtered_attr_does_not_hide_another_with_the_same_drv(tmp_path: Path) -> None:
    fake_nix = tmp_path / "nix"
    fake_nix.write_text("#!/usr/bin/env bash\n")
    fake_nix.chmod(0o755)
    build_queue: JobQueue = JobQueue()
    upload_queue: UploadQueue = UploadQueue()
    drv, outputs = "/nix/store/aaa-foo.drv", {"out": "/nix/store/aaa-foo"}
    for attr, skip in [("filtered", True), ("uploaded", False), ("alias", False)]:
        build_queue.put_nowait(Job(attr, drv, outputs, skip))
    build_queue.put_nowait(StopTask())

    async def go() -> None:
        async with AsyncExitStack() as stack:
            await run_builds(
                stack,
                build_queue,
                [upload_queue],
                [],
                asyncio.Queue(),
                opts=Options(nix_bin=[str(fake_nix)], build_gcroot_dir=tmp_path),
            )

    asyncio.run(go())
    items = [upload_queue.get_nowait() for _ in range(upload_queue.qsize())]
    assert [(i.attr, i.skip) for i in items if isinstance(i, UploadItem)] == [
        ("filtered", True),
        ("uploaded", False),
    ]
