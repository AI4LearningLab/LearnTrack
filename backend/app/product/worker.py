"""One durable worker. Executes only explicitly queued development jobs, one item at a time."""
import asyncio
import time
from sqlalchemy import select, text
from app import models as m
from app.core.config import get_settings
from app.providers.factory import build_provider
from app.experiments.runner import ExperimentService
from .api import sf, graph
from .job import ProductJob


def main():
    s=get_settings()
    # A global advisory lock ensures only one product worker claims jobs. A crashed process releases it.
    with sf().kw['bind'].connect() as conn:
        if not conn.execute(text('SELECT pg_try_advisory_lock(764301729)')).scalar():
            raise SystemExit('Another product worker is active')
        conn.commit()
        with sf()() as db:
            for job in db.scalars(select(ProductJob).where(ProductJob.status.in_(('RUNNING','CANCEL_REQUESTED')))):
                job.status='FAILED'; job.error='Worker restarted; explicitly resume to continue.'
            db.commit()
        while True:
            with sf()() as db:
                j=db.scalar(select(ProductJob).where(ProductJob.status=='QUEUED').order_by(ProductJob.requested_at).with_for_update(skip_locked=True).limit(1))
                if j:
                    rid=j.run_id; j.status='RUNNING'; j.error=None; db.commit()
                else: rid=None
            if rid is None:
                time.sleep(2); continue
            try:
                with sf()() as db:
                    run=db.get(m.ExperimentRun,rid)
                    if run.frozen_config['config']['split'] not in ('development','dev_variant'):
                        raise ValueError('Held-out execution requires verified original research checkout')
                # Each iteration invokes the existing resumable runner for a single item. Cancellation is checked
                # between items, never discarding accepted results or interrupting an in-flight provider call.
                with graph() as g:
                    svc=ExperimentService(sf(),g,lambda name:build_provider(name,s))
                    async def execute_items():
                        out=svc.status(rid)
                        while True:
                            with sf()() as db:
                                if db.get(ProductJob,rid).status=='CANCEL_REQUESTED': return out
                            before=out
                            out=await svc.execute(rid,max_items=1)
                            if out['status']=='COMPLETED' or out.get('stop_reason') or out['status']=='CANCELLED' or out==before:
                                return out
                    out=asyncio.run(execute_items())
                    with sf()() as db:
                        j=db.scalar(select(ProductJob).where(ProductJob.run_id==rid).with_for_update())
                        if j.status=='CANCEL_REQUESTED':
                            j.status='CANCELLED'
                        else:
                            j.status='DONE' if out['status']=='COMPLETED' else 'FAILED'
                            j.error=None if j.status=='DONE' else 'Run incomplete; inspect item status and stop reason.'
                        db.commit()
            except Exception as exc:
                with sf()() as db:
                    j=db.scalar(select(ProductJob).where(ProductJob.run_id==rid).with_for_update())
                    if j.status=='CANCEL_REQUESTED': j.status='CANCELLED'
                    else: j.status='FAILED'; j.error=type(exc).__name__+'; inspect research status or worker logs.'
                    db.commit()
                print(f'Job {rid}: {type(exc).__name__}',flush=True)

if __name__=='__main__': main()
