"""An Excel job interrupted mid-file (crash/DB error) resumes without re-applying rows."""
import uuid

import pytest

import app.ingestion.excel as excel
from app.db.invariants import check_invariants
from tests.excel_helpers import row, write_xlsx


def test_interrupted_job_resumes_after_last_committed_row(run, tmp_path, monkeypatch):
    path = write_xlsx(tmp_path / "f.xlsx", [row(i) for i in range(1, 11)])  # excel rows 2..11
    job_id = uuid.uuid4()
    real_apply = excel.apply_batch
    calls = {"n": 0}

    async def flaky_apply(conn, inputs, source):
        calls["n"] += 1
        if calls["n"] == 3:
            raise RuntimeError("simulated crash in 3rd chunk")
        return await real_apply(conn, inputs, source)

    async def t(pool):
        async with pool.connection() as conn:
            await conn.execute("INSERT INTO upload_jobs (job_id, file_sha256, stored_path, status) "
                               "VALUES (%s, %s, %s, 'pending')", (job_id, "a" * 64, str(path)))
        monkeypatch.setattr(excel, "apply_batch", flaky_apply)
        with pytest.raises(RuntimeError):
            await excel.process_job(pool, job_id, chunk_size=3)
        async with pool.connection() as conn:
            status, last_row = await (await conn.execute(
                "SELECT status, last_row FROM upload_jobs WHERE job_id = %s", (job_id,))).fetchone()
            n_changes = (await (await conn.execute("SELECT count(*) FROM product_changes")).fetchone())[0]
        assert status == "processing" and last_row == 7 and n_changes == 6  # 2 chunks committed

        monkeypatch.setattr(excel, "apply_batch", real_apply)
        result = await excel.process_job(pool, job_id, chunk_size=3)
        assert result["NEW"] == 10
        async with pool.connection() as conn:
            assert (await (await conn.execute("SELECT count(*) FROM product_changes")).fetchone())[0] == 10
            assert (await (await conn.execute("SELECT count(*) FROM ingest_inbox")).fetchone())[0] == 10
            assert await check_invariants(conn) == {}
            assert (await (await conn.execute("SELECT status FROM upload_jobs")).fetchone())[0] == "completed"
    run(t)
