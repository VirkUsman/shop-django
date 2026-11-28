# Django 5.2 wants mysqlclient, which needs the MySQL C headers to build.
# PyMySQL is pure Python and speaks the same protocol, so it stands in.
import pymysql

pymysql.version_info = (2, 2, 1, "final", 0)
pymysql.install_as_MySQLdb()

from .celery import app as celery_app  # noqa: E402

__all__ = ("celery_app",)
