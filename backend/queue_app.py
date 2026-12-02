"""Celery worker configuration for Docker Compose deployments."""
import os
from celery import Celery
from .jobs import execute

celery = Celery("drivepdf", broker=os.environ["CELERY_BROKER_URL"])
celery.conf.update(task_ignore_result=True, worker_prefetch_multiplier=1)
celery.task(name="drivepdf.execute")(execute)
