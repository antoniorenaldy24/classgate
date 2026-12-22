"""APScheduler dalam proses hub."""

from __future__ import annotations

import logging
from datetime import datetime

from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import FastAPI

from classgate_hub.dispatcher import run_dispatcher
from classgate_hub.ess import EssJob
from classgate_hub.pnc import PncEngine
from classgate_hub.retention import purge_attachments, purge_expired, purge_past_semesters
from classgate_hub.scheduler.service import WIB, SessionScheduler

logger = logging.getLogger("classgate_hub.scheduler")


def start_background_scheduler(app: FastAPI) -> BackgroundScheduler:
    """Start satu instance APScheduler dengan tick tiap menit dan create 05.00."""

    service = SessionScheduler()
    hooks = getattr(app.state, "scheduler_hooks", None)
    if hooks is not None:
        service.hooks = hooks

    def run_tick() -> None:
        with app.state.session_factory() as session:
            try:
                service.tick(session)
            except Exception:
                session.rollback()
                logger.exception("scheduler_tick_gagal")

    def run_create() -> None:
        with app.state.session_factory() as session:
            try:
                service.create_daily_sessions(session)
                session.commit()
            except Exception:
                session.rollback()
                logger.exception("scheduler_create_gagal")

    scheduler = BackgroundScheduler(timezone=WIB, daemon=True)
    scheduler.add_job(
        run_tick,
        trigger="cron",
        minute="*",
        id="session-tick",
        max_instances=1,
        coalesce=True,
    )
    scheduler.add_job(
        run_create,
        trigger="cron",
        hour=5,
        minute=0,
        id="session-create",
        max_instances=1,
        coalesce=True,
    )

    def run_outside_hours() -> None:
        with app.state.session_factory() as session:
            try:
                PncEngine(session, now=datetime.now(WIB)).evaluate_outside_hours()
            except Exception:
                session.rollback()
                logger.exception("pnc_outside_hours_gagal")

    scheduler.add_job(
        run_outside_hours,
        trigger="cron",
        hour=6,
        minute=30,
        day_of_week="mon-fri",
        id="pnc-outside-hours",
        max_instances=1,
        coalesce=True,
    )

    def run_ess_weekly() -> None:
        with app.state.session_factory() as session:
            try:
                EssJob(session, now=datetime.now(WIB)).run_week()
            except Exception:
                session.rollback()
                logger.exception("ess_weekly_gagal")

    scheduler.add_job(
        run_ess_weekly,
        trigger="cron",
        day_of_week="sat",
        hour=0,
        minute=5,
        id="ess-weekly",
        max_instances=1,
        coalesce=True,
    )

    def run_dispatch() -> None:
        try:
            run_dispatcher(app.state.session_factory, app.state.settings)
        except Exception:
            logger.exception("dispatcher_gagal")

    scheduler.add_job(
        run_dispatch,
        trigger="interval",
        seconds=20,
        id="whatsapp-dispatch",
        max_instances=1,
        coalesce=True,
    )

    def run_retention() -> None:
        with app.state.session_factory() as session:
            try:
                purge_expired(session)
                purge_past_semesters(session)
                purge_attachments(session, app.state.settings.upload_dir)
            except Exception:
                session.rollback()
                logger.exception("retensi_gagal")

    scheduler.add_job(
        run_retention,
        trigger="cron",
        hour=2,
        minute=0,
        id="retention",
        max_instances=1,
        coalesce=True,
    )
    scheduler.start()
    logger.info("scheduler_started")
    return scheduler
