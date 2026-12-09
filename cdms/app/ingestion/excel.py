"""Excel row parsing + chunked processing (step 4). Row event_id = f"{file_sha256}:{row}"."""


async def process_job(job_id: str) -> None:
    raise NotImplementedError
