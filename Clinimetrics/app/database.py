from pathlib import Path
from typing import Literal

import pymysql
from pydantic import Field, SecretStr
import os
import re
from pydantic import BaseModel

ROOT = Path(__file__).resolve().parents[1]


class Settings(BaseModel):
    @classmethod
    def from_env(cls):
        return cls(**{key: os.environ["CF_" + key.upper()] for key in ('env','root_path','db_host','db_port','db_name','db_user','db_password','demo','admin_name','admin_email')
                      if "CF_" + key.upper() in os.environ})

    env: Literal["development", "test", "production"] = "development"
    db_host: str = "127.0.0.1"
    db_port: int = Field(3306, ge=1, le=65535)
    db_name: str = "clinicas_finanzas"
    db_user: str = "clinicas_app"
    db_password: SecretStr = SecretStr("")
    demo: bool = False
    reports_enabled: bool = False
    admin_name: str = ""
    admin_email: str = ""
    smtp_host: str = "mail.somosprosalud.cl"
    smtp_port: int = 587
    smtp_from: str = "no-reply@somosprosalud.cl"
    smtp_user: str = "no-reply@somosprosalud.cl"
    smtp_password: SecretStr = SecretStr("")
    # Solo segmentos seguros. Se inserta también en atributos HTML.
    root_path: str = Field(default="", max_length=160, pattern=r"^(/[a-zA-Z0-9_-]+)*$")
    public_url: str = "http://127.0.0.1:8000"


def connect(cfg, *, local_maintenance=False):
    if not cfg.db_password.get_secret_value() and not (local_maintenance and cfg.db_host in ('127.0.0.1','localhost')):
        raise ValueError("Falta CF_DB_PASSWORD")
    return pymysql.connect(
        host=cfg.db_host, port=cfg.db_port, user=cfg.db_user,
        password=cfg.db_password.get_secret_value(), database=cfg.db_name,
        charset="utf8mb4", init_command="SET time_zone='+00:00'", connect_timeout=3, read_timeout=5, write_timeout=5,
    )


def migrations():
    return sorted((ROOT / "migrations").glob("[0-9]*.sql"))


def check_database(cfg):
    with connect(cfg) as db, db.cursor() as cur:
        try:
            cur.execute("SELECT version FROM cf_migrations")
        except pymysql.err.ProgrammingError as exc:
            if exc.args[0] == 1146:
                return False
            raise
        applied = {row[0] for row in cur.fetchall()}
        return bool(applied) and applied == {path.name for path in migrations()}


def apply_statement(cur, sql):
    # Las migraciones históricas usan dos extensiones de MariaDB. MySQL
    # necesita comprobar los objetos antes de emitir estas instrucciones.
    index = re.match(r"CREATE (?:UNIQUE )?INDEX IF NOT EXISTS (\w+) ON (\w+)\(", sql, re.I)
    if index:
        name, table = index.groups()
        cur.execute("""SELECT 1 FROM information_schema.statistics
                       WHERE table_schema=DATABASE() AND table_name=%s AND index_name=%s LIMIT 1""",
                    (table, name))
        if not cur.fetchone():
            cur.execute(sql.replace("IF NOT EXISTS ", "", 1))
        return
    alter = re.match(r"ALTER TABLE (\w+) (ADD COLUMN IF NOT EXISTS .*)", sql, re.S)
    if alter:
        table, clauses = alter.groups()
        cur.execute("""SELECT column_name FROM information_schema.columns
                       WHERE table_schema=DATABASE() AND table_name=%s""", (table,))
        existing = {row[0].lower() for row in cur.fetchall()}
        pending = []
        # Separar operaciones sin dividir DECIMAL(24,10) ni la lista de ENUM.
        for part in re.split(r",\s*(?=ADD COLUMN IF NOT EXISTS |MODIFY )", clauses):
            column = re.match(r"ADD COLUMN IF NOT EXISTS (\w+) ", part)
            if column and column[1].lower() in existing:
                continue
            pending.append(part.replace("ADD COLUMN IF NOT EXISTS ", "ADD COLUMN ", 1))
        if pending:
            cur.execute(f"ALTER TABLE {table} " + ", ".join(pending))
        return
    cur.execute(sql)


def migrate(cfg, *, local_maintenance=False):
    with connect(cfg,local_maintenance=local_maintenance) as db, db.cursor() as cur:
        cur.execute("SELECT VERSION()")
        version = cur.fetchone()[0]
        if "mariadb" not in version.lower() and tuple(map(int, re.findall(r"\d+", version)[:3])) < (8,0,29):
            raise RuntimeError("CliniMetrics requiere MySQL 8.0.29 o posterior")
        cur.execute("SELECT GET_LOCK(CONCAT('cf:', LEFT(SHA2(DATABASE(),256),60)), 5)")
        if cur.fetchone()[0] != 1:
            raise RuntimeError("Migración en curso")
        cur.execute("CREATE TABLE IF NOT EXISTS cf_migrations ("
                    "version VARCHAR(150) PRIMARY KEY, applied_utc DATETIME NOT NULL)")
        cur.execute("SELECT version FROM cf_migrations")
        applied = {row[0] for row in cur.fetchall()}
        paths = migrations()
        if applied - {path.name for path in paths}:
            raise RuntimeError("El esquema contiene migraciones desconocidas. Revisa la versión de la aplicación.")
        for path in paths:
            if path.name in applied:
                continue
            # Una o varias sentencias simples, cada una termina en punto y coma al final de línea.
            statements = path.read_text(encoding="utf-8").strip().split(";\n")
            for statement in statements:
                if statement.strip():
                    apply_statement(cur, statement.strip())
            private_accounts = ROOT / "meta-accounts.private.json"
            if path.name == "012_gmail.sql" and private_accounts.exists() and cfg.env != "test":
                import json
                for center, system, waba in json.loads(private_accounts.read_text(encoding="utf-8-sig")):
                    if system not in ("CRM","SNW") or not re.fullmatch(r"[0-9]{5,32}",waba):
                        raise ValueError("Cuenta Meta inválida")
                    cur.execute("""INSERT INTO meta_accounts(waba,center_id,system_code)
                        SELECT %s,id,%s FROM centers WHERE code=%s""",(waba,system,center))
                    if cur.rowcount != 1:
                        raise ValueError("Clínica Meta desconocida")
            cur.execute("INSERT INTO cf_migrations VALUES (%s, UTC_TIMESTAMP())", (path.name,))
            db.commit()
            print(path.name)


if __name__ == "__main__":
    import argparse
    from getpass import getpass
    parser = argparse.ArgumentParser()
    parser.add_argument("--user", help="Cuenta de mantenimiento de MySQL o MariaDB")
    args = parser.parse_args()
    cfg = Settings.from_env()
    if args.user:
        cfg.db_user = args.user
        cfg.db_password = SecretStr(getpass("Clave de mantenimiento de la base de datos: "))
    migrate(cfg, local_maintenance=bool(args.user))
