from __future__ import annotations

import csv
from datetime import date

from fastapi import APIRouter, HTTPException
from apps.api.dependencies import output_dir, source_context
from governance.catalog import catalog as semantic_catalog, query as semantic_query, metric as semantic_metric
from governance.catalog import UnsupportedFilter

router = APIRouter()


@router.get("/api/v1/semantic/catalog", tags=["语义层"])
def get_semantic_catalog():
    try:
        return semantic_catalog(context=source_context(output_dir()))
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=503, detail="指标产物缺失或无效") from exc


@router.get("/api/v1/semantic/queries/{query_id}", tags=["语义层"])
def get_semantic_query(query_id: str):
    try:
        directory = output_dir()
        return semantic_query(query_id, directory, context=source_context(directory))
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="未知指标查询") from exc
    except (OSError, ValueError, csv.Error) as exc:
        raise HTTPException(status_code=503, detail="指标产物缺失或无效") from exc


@router.get("/api/v1/semantic/metrics/{metric_id}", tags=["语义层"])
def get_semantic_metric(metric_id: str, date_from: date | None = None,
                        date_to: date | None = None, workshop_code: str | None = None):
    if date_from and date_to and date_from > date_to:
        raise HTTPException(status_code=422, detail="起始日期晚于结束日期")
    try:
        directory = output_dir()
        return semantic_metric(metric_id, directory, date_from, date_to, workshop_code,
                               context=source_context(directory))
    except UnsupportedFilter as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except KeyError as exc:
        if exc.args[0] == metric_id:
            raise HTTPException(status_code=404, detail="未知指标") from exc
        raise HTTPException(status_code=503, detail="指标产物字段缺失") from exc
    except (OSError, ValueError, csv.Error) as exc:
        raise HTTPException(status_code=503, detail="指标产物缺失或无效") from exc
