import asyncio
import logging
import sys

import pytest

import pytilpack.tqdm


def test_tqdm_stream_handler(capsys):
    logger = logging.getLogger("test")
    logger.setLevel(logging.INFO)
    handler = pytilpack.tqdm.TqdmStreamHandler()
    logger.addHandler(handler)
    try:
        handler.setFormatter(logging.Formatter("[%(levelname)-5s] %(message)s"))

        logger.debug("debug")
        logger.info("info")
        logger.warning("warning")
        logger.error("error")
        logger.critical("critical")

        assert capsys.readouterr().err == "[INFO ] info\n[WARNING] warning\n[ERROR] error\n[CRITICAL] critical\n"
    finally:
        logger.removeHandler(handler)
        handler.close()


@pytest.mark.parametrize(
    "flags,during,after",
    [
        ({}, ("", ""), ("stdout\n", "stderr\n")),
        ({"capture_stdout": True, "capture_stderr": False}, ("", "stderr\n"), ("stdout\n", "")),
    ],
)
def test_capture(capsys, flags, during, after):
    with pytilpack.tqdm.capture(**flags):
        print("stderr", file=sys.stderr)
        print("stdout")
        assert capsys.readouterr() == during
    assert capsys.readouterr() == after


def test_write_to_stream_obtained_during_capture(capsys: pytest.CaptureFixture[str]) -> None:
    with pytilpack.tqdm.capture():
        stream = sys.stdout
    print("late", file=stream)
    assert capsys.readouterr().out == "late\n"


@pytest.mark.asyncio
async def test_capture_overlapping(capsys: pytest.CaptureFixture[str]) -> None:
    started = asyncio.Event()
    finish = asyncio.Event()

    async def second() -> None:
        with pytilpack.tqdm.capture():
            print("B")
            print("err B", file=sys.stderr)
            started.set()
            await finish.wait()

    async with asyncio.timeout(10), asyncio.TaskGroup() as group:
        with pytest.raises(RuntimeError, match="stop"), pytilpack.tqdm.capture():
            print("A")
            print("err A", file=sys.stderr)
            group.create_task(second())
            await started.wait()
            raise RuntimeError("stop")
        finish.set()

    print("after")
    print("err after", file=sys.stderr)
    assert capsys.readouterr() == ("A\nB\nafter\n", "err A\nerr B\nerr after\n")
