import asyncio

import pytest


@pytest.fixture(autouse=True)
async def eager_tasks():
    """Run async tests with eager tasks, as Textual's App.run() does: a new task starts
    running inside create_task(). The queue once relied on the opposite and never ran
    in the real app, although every test passed."""
    loop = asyncio.get_running_loop()
    old = loop.get_task_factory()
    loop.set_task_factory(asyncio.eager_task_factory)
    yield
    loop.set_task_factory(old)
