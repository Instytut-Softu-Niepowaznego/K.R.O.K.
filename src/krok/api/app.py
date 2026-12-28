from functools import cache
from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from krok.model import Dataset
from krok.solver import solve_plan

from .view import PlanView, plan_view

SOLVE_SECONDS = 60


def create_app(ds: Dataset, pages: Path | None = None) -> FastAPI:
  app = FastAPI(title="K.R.O.K.")

  @cache
  def current_view() -> PlanView:
    calendar = ds.calendar
    return plan_view(ds, solve_plan(ds, calendar.semester_start, calendar.semester_end, SOLVE_SECONDS))

  @app.get("/api/plan")
  def get_plan() -> PlanView:
    return current_view()

  if pages is not None:
    app.mount("/", StaticFiles(directory=pages, html=True))
  return app
