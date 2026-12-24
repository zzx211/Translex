from __future__ import annotations

from fastapi import Request


def get_db(request: Request):
    return request.app.state.db


def get_settings(request: Request):
    return request.app.state.settings


def get_doc_service(request: Request):
    return request.app.state.doc_service


def get_reader_service(request: Request):
    return request.app.state.reader_service


def get_glossary(request: Request):
    return request.app.state.glossary


def get_model_manager(request: Request):
    return request.app.state.model_manager


def get_worker(request: Request):
    return request.app.state.worker


def get_export_service(request: Request):
    return request.app.state.export_service


def get_data_manager(request: Request):
    return request.app.state.data_manager


def get_broker(request: Request):
    return request.app.state.broker


def get_layout_service(request: Request):
    return request.app.state.layout_service


def get_ocr_service(request: Request):
    return request.app.state.ocr_service
