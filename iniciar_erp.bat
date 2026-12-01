
@echo off
title CONSULTORA ERP

cd /d C:\Consultor-erp

call venv\Scripts\activate.bat

python manage.py runserver 0.0.0.0:8000
