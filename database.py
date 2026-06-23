import os
import re
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path


def get_database_path():
    configured_path = os.environ.get("AGRO_DATABASE_PATH")
    if configured_path:
        return Path(configured_path).expanduser().resolve()
    return Path(__file__).resolve().parent / "database.db"


DATABASE_PATH = get_database_path()

NEW_COLUMNS = {
    "safras": {
        "id",
        "nome",
        "cultura",
        "ano",
        "lucro_bruto_previsto",
        "observacao",
    },
    "gastos": {"id", "safra_id", "data", "categoria", "valor", "descricao"},
    "atividades": {"id", "safra_id", "data", "tipo", "descricao"},
}


def get_connection():
    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DATABASE_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    with closing(get_connection()) as conn:
        migrate_old_schema(conn)
        create_tables(conn)
        conn.execute("DROP TABLE IF EXISTS planejamentos")
        conn.execute("DROP TABLE IF EXISTS planejamento")
        conn.commit()


def create_tables(conn):
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS produtores (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nome TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE,
            pin_hash TEXT NOT NULL DEFAULT ''
        )
        """
    )
    ensure_produtores_pin_hash(conn)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS safras (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            produtor_id INTEGER,
            nome TEXT NOT NULL,
            cultura TEXT NOT NULL,
            ano TEXT NOT NULL,
            lucro_bruto_previsto REAL NOT NULL,
            observacao TEXT,
            FOREIGN KEY (produtor_id) REFERENCES produtores(id) ON DELETE CASCADE
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS gastos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            safra_id INTEGER,
            data TEXT NOT NULL,
            categoria TEXT NOT NULL,
            valor REAL NOT NULL,
            descricao TEXT,
            FOREIGN KEY (safra_id) REFERENCES safras(id) ON DELETE CASCADE
        )
        """
    )
    ensure_safras_produtor_id(conn)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS atividades (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            safra_id INTEGER,
            data TEXT NOT NULL,
            tipo TEXT NOT NULL,
            descricao TEXT,
            FOREIGN KEY (safra_id) REFERENCES safras(id) ON DELETE CASCADE
        )
        """
    )


def table_exists(conn, table_name):
    return (
        conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
            (table_name,),
        ).fetchone()
        is not None
    )


def get_table_columns(conn, table_name):
    return {
        row["name"] for row in conn.execute(f"PRAGMA table_info({table_name})")
    }


def ensure_produtores_pin_hash(conn):
    if table_exists(conn, "produtores"):
        columns = get_table_columns(conn, "produtores")
        if "pin_hash" not in columns:
            conn.execute(
                "ALTER TABLE produtores ADD COLUMN pin_hash TEXT NOT NULL DEFAULT ''"
            )


def ensure_safras_produtor_id(conn):
    if table_exists(conn, "safras"):
        columns = get_table_columns(conn, "safras")
        if "produtor_id" not in columns:
            conn.execute("ALTER TABLE safras ADD COLUMN produtor_id INTEGER")


def rename_for_migration(conn, table_name):
    legacy_name = f"{table_name}_migracao"
    conn.execute(f"DROP TABLE IF EXISTS {legacy_name}")
    conn.execute(f"ALTER TABLE {table_name} RENAME TO {legacy_name}")
    return legacy_name


def extract_year(name):
    match = re.search(r"\b(19|20)\d{2}\b", name or "")
    return match.group(0) if match else str(datetime.now().year)


def migrate_old_schema(conn):
    legacy_tables = {}

    for table_name, expected_columns in NEW_COLUMNS.items():
        if table_exists(conn, table_name):
            current_columns = get_table_columns(conn, table_name)
            if not expected_columns.issubset(current_columns):
                legacy_tables[table_name] = rename_for_migration(conn, table_name)

    create_tables(conn)

    planning_table = None
    if table_exists(conn, "planejamentos"):
        planning_table = "planejamentos"
    elif table_exists(conn, "planejamento"):
        planning_table = "planejamento"

    if planning_table:
        columns = get_table_columns(conn, planning_table)
        if {"safra", "receita"}.issubset(columns):
            rows = conn.execute(
                f"SELECT safra AS nome, receita AS lucro_bruto FROM {planning_table}"
            ).fetchall()
        elif {"nome_safra", "receita_prevista"}.issubset(columns):
            rows = conn.execute(
                f"""
                SELECT nome_safra AS nome, receita_prevista AS lucro_bruto
                FROM {planning_table}
                """
            ).fetchall()
        else:
            rows = []

        for row in rows:
            nome = row["nome"] or "Safra migrada"
            conn.execute(
                """
                INSERT INTO safras
                    (nome, cultura, ano, lucro_bruto_previsto, observacao)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    nome,
                    "Não informada",
                    extract_year(nome),
                    float(row["lucro_bruto"] or 0),
                    "Cadastro migrado do antigo planejamento financeiro.",
                ),
            )

    default_safra_id = conn.execute(
        "SELECT id FROM safras ORDER BY id LIMIT 1"
    ).fetchone()
    default_safra_id = default_safra_id["id"] if default_safra_id else None

    legacy_gastos = legacy_tables.get("gastos")
    if legacy_gastos:
        columns = get_table_columns(conn, legacy_gastos)
        if {"data", "categoria", "valor", "descricao"}.issubset(columns):
            conn.execute(
                f"""
                INSERT INTO gastos (safra_id, data, categoria, valor, descricao)
                SELECT ?, data, categoria, valor, descricao
                FROM {legacy_gastos}
                """,
                (default_safra_id,),
            )
        conn.execute(f"DROP TABLE {legacy_gastos}")

    legacy_atividades = legacy_tables.get("atividades")
    if legacy_atividades:
        columns = get_table_columns(conn, legacy_atividades)
        if {"data", "tipo", "descricao"}.issubset(columns):
            conn.execute(
                f"""
                INSERT INTO atividades (safra_id, data, tipo, descricao)
                SELECT ?, data, tipo, descricao
                FROM {legacy_atividades}
                """,
                (default_safra_id,),
            )
        conn.execute(f"DROP TABLE {legacy_atividades}")

    legacy_safras = legacy_tables.get("safras")
    if legacy_safras:
        conn.execute(f"DROP TABLE {legacy_safras}")


def buscar_produtor_por_id(produtor_id):
    with closing(get_connection()) as conn:
        return conn.execute(
            """
            SELECT id, nome, email, pin_hash
            FROM produtores
            WHERE id = ?
            """,
            (produtor_id,),
        ).fetchone()


def buscar_produtor_por_email(email):
    with closing(get_connection()) as conn:
        return conn.execute(
            """
            SELECT id, nome, email, pin_hash
            FROM produtores
            WHERE email = ?
            """,
            (email.strip().lower(),),
        ).fetchone()


def criar_produtor(nome, email, pin_hash):
    nome = nome.strip()
    email = email.strip().lower()

    with closing(get_connection()) as conn:
        total_produtores = conn.execute(
            "SELECT COUNT(*) AS total FROM produtores"
        ).fetchone()["total"]

        cursor = conn.execute(
            "INSERT INTO produtores (nome, email, pin_hash) VALUES (?, ?, ?)",
            (nome, email, pin_hash),
        )
        produtor_id = cursor.lastrowid

        if total_produtores == 0:
            conn.execute(
                "UPDATE safras SET produtor_id = ? WHERE produtor_id IS NULL",
                (produtor_id,),
            )

        conn.commit()
        return conn.execute(
            "SELECT id, nome, email, pin_hash FROM produtores WHERE id = ?",
            (produtor_id,),
        ).fetchone()


def atualizar_pin_produtor(produtor_id, pin_hash):
    with closing(get_connection()) as conn:
        conn.execute(
            "UPDATE produtores SET pin_hash = ? WHERE id = ?",
            (pin_hash, produtor_id),
        )
        conn.commit()


def inserir_safra(
    produtor_id, nome, cultura, ano, lucro_bruto_previsto, observacao
):
    with closing(get_connection()) as conn:
        cursor = conn.execute(
            """
            INSERT INTO safras
                (produtor_id, nome, cultura, ano, lucro_bruto_previsto, observacao)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (produtor_id, nome, cultura, ano, lucro_bruto_previsto, observacao),
        )
        conn.commit()
        return cursor.lastrowid


def listar_safras(produtor_id=None):
    query = """
        SELECT
            s.id,
            s.produtor_id,
            s.nome,
            s.cultura,
            s.ano,
            s.lucro_bruto_previsto,
            s.observacao,
            (
                SELECT COUNT(*)
                FROM gastos g
                WHERE g.safra_id = s.id
            ) AS quantidade_gastos,
            (
                SELECT COUNT(*)
                FROM atividades a
                WHERE a.safra_id = s.id
            ) AS quantidade_atividades,
            COALESCE((
                SELECT SUM(g.valor)
                FROM gastos g
                WHERE g.safra_id = s.id
            ), 0) AS total_gastos
        FROM safras s
    """
    params = []
    if produtor_id is not None:
        query += " WHERE s.produtor_id = ?"
        params.append(produtor_id)
    query += " ORDER BY s.ano DESC, s.id DESC"

    with closing(get_connection()) as conn:
        return conn.execute(query, params).fetchall()


def buscar_safra(safra_id, produtor_id=None):
    query = """
        SELECT
            id,
            produtor_id,
            nome,
            cultura,
            ano,
            lucro_bruto_previsto,
            observacao
        FROM safras
        WHERE id = ?
    """
    params = [safra_id]
    if produtor_id is not None:
        query += " AND produtor_id = ?"
        params.append(produtor_id)

    with closing(get_connection()) as conn:
        return conn.execute(query, params).fetchone()


def atualizar_safra(
    safra_id, nome, cultura, ano, lucro_bruto_previsto, observacao, produtor_id=None
):
    query = """
        UPDATE safras
        SET nome = ?, cultura = ?, ano = ?,
            lucro_bruto_previsto = ?, observacao = ?
        WHERE id = ?
    """
    params = [nome, cultura, ano, lucro_bruto_previsto, observacao, safra_id]
    if produtor_id is not None:
        query += " AND produtor_id = ?"
        params.append(produtor_id)

    with closing(get_connection()) as conn:
        conn.execute(query, params)
        conn.commit()


def excluir_safra(safra_id, produtor_id=None):
    query = "DELETE FROM safras WHERE id = ?"
    params = [safra_id]
    if produtor_id is not None:
        query += " AND produtor_id = ?"
        params.append(produtor_id)

    with closing(get_connection()) as conn:
        conn.execute(query, params)
        conn.commit()


def inserir_gasto(safra_id, data, categoria, valor, descricao):
    with closing(get_connection()) as conn:
        conn.execute(
            """
            INSERT INTO gastos (safra_id, data, categoria, valor, descricao)
            VALUES (?, ?, ?, ?, ?)
            """,
            (safra_id, data, categoria, valor, descricao),
        )
        conn.commit()


def listar_gastos(safra_id=None, produtor_id=None):
    query = """
        SELECT
            g.id,
            g.safra_id,
            g.data,
            g.categoria,
            g.valor,
            g.descricao,
            s.nome AS safra_nome
        FROM gastos g
        LEFT JOIN safras s ON s.id = g.safra_id
    """
    conditions = []
    params = []
    if safra_id is not None:
        conditions.append("g.safra_id = ?")
        params.append(safra_id)
    if produtor_id is not None:
        conditions.append("s.produtor_id = ?")
        params.append(produtor_id)
    if conditions:
        query += " WHERE " + " AND ".join(conditions)
    query += " ORDER BY g.data DESC, g.id DESC"

    with closing(get_connection()) as conn:
        return conn.execute(query, params).fetchall()


def buscar_gasto(gasto_id, produtor_id=None):
    query = """
        SELECT
            g.id,
            g.safra_id,
            g.data,
            g.categoria,
            g.valor,
            g.descricao
        FROM gastos g
        LEFT JOIN safras s ON s.id = g.safra_id
        WHERE g.id = ?
    """
    params = [gasto_id]
    if produtor_id is not None:
        query += " AND s.produtor_id = ?"
        params.append(produtor_id)

    with closing(get_connection()) as conn:
        return conn.execute(query, params).fetchone()


def atualizar_gasto(
    gasto_id, safra_id, data, categoria, valor, descricao, produtor_id=None
):
    query = """
        UPDATE gastos
        SET safra_id = ?, data = ?, categoria = ?, valor = ?, descricao = ?
        WHERE id = ?
    """
    params = [safra_id, data, categoria, valor, descricao, gasto_id]
    if produtor_id is not None:
        query += """
            AND EXISTS (
                SELECT 1
                FROM safras s
                WHERE s.id = gastos.safra_id
                  AND s.produtor_id = ?
            )
        """
        params.append(produtor_id)

    with closing(get_connection()) as conn:
        conn.execute(query, params)
        conn.commit()


def excluir_gasto(gasto_id, produtor_id=None):
    query = "DELETE FROM gastos WHERE id = ?"
    params = [gasto_id]
    if produtor_id is not None:
        query += """
            AND EXISTS (
                SELECT 1
                FROM safras s
                WHERE s.id = gastos.safra_id
                  AND s.produtor_id = ?
            )
        """
        params.append(produtor_id)

    with closing(get_connection()) as conn:
        conn.execute(query, params)
        conn.commit()


def inserir_atividade(safra_id, data, tipo, descricao):
    with closing(get_connection()) as conn:
        conn.execute(
            """
            INSERT INTO atividades (safra_id, data, tipo, descricao)
            VALUES (?, ?, ?, ?)
            """,
            (safra_id, data, tipo, descricao),
        )
        conn.commit()


def listar_atividades(safra_id=None, produtor_id=None):
    query = """
        SELECT
            a.id,
            a.safra_id,
            a.data,
            a.tipo,
            a.descricao,
            s.nome AS safra_nome
        FROM atividades a
        LEFT JOIN safras s ON s.id = a.safra_id
    """
    conditions = []
    params = []
    if safra_id is not None:
        conditions.append("a.safra_id = ?")
        params.append(safra_id)
    if produtor_id is not None:
        conditions.append("s.produtor_id = ?")
        params.append(produtor_id)
    if conditions:
        query += " WHERE " + " AND ".join(conditions)
    query += " ORDER BY a.data DESC, a.id DESC"

    with closing(get_connection()) as conn:
        return conn.execute(query, params).fetchall()


def buscar_atividade(atividade_id, produtor_id=None):
    query = """
        SELECT
            a.id,
            a.safra_id,
            a.data,
            a.tipo,
            a.descricao
        FROM atividades a
        LEFT JOIN safras s ON s.id = a.safra_id
        WHERE a.id = ?
    """
    params = [atividade_id]
    if produtor_id is not None:
        query += " AND s.produtor_id = ?"
        params.append(produtor_id)

    with closing(get_connection()) as conn:
        return conn.execute(query, params).fetchone()


def atualizar_atividade(
    atividade_id, safra_id, data, tipo, descricao, produtor_id=None
):
    query = """
        UPDATE atividades
        SET safra_id = ?, data = ?, tipo = ?, descricao = ?
        WHERE id = ?
    """
    params = [safra_id, data, tipo, descricao, atividade_id]
    if produtor_id is not None:
        query += """
            AND EXISTS (
                SELECT 1
                FROM safras s
                WHERE s.id = atividades.safra_id
                  AND s.produtor_id = ?
            )
        """
        params.append(produtor_id)

    with closing(get_connection()) as conn:
        conn.execute(query, params)
        conn.commit()


def excluir_atividade(atividade_id, produtor_id=None):
    query = "DELETE FROM atividades WHERE id = ?"
    params = [atividade_id]
    if produtor_id is not None:
        query += """
            AND EXISTS (
                SELECT 1
                FROM safras s
                WHERE s.id = atividades.safra_id
                  AND s.produtor_id = ?
            )
        """
        params.append(produtor_id)

    with closing(get_connection()) as conn:
        conn.execute(query, params)
        conn.commit()


def obter_resumo_safra(safra_id, produtor_id=None):
    query = """
        SELECT
            s.id,
            s.produtor_id,
            s.nome,
            s.cultura,
            s.ano,
            s.lucro_bruto_previsto,
            s.observacao,
            COALESCE((
                SELECT SUM(g.valor)
                FROM gastos g
                WHERE g.safra_id = s.id
            ), 0) AS total_gastos,
            s.lucro_bruto_previsto - COALESCE((
                SELECT SUM(g.valor)
                FROM gastos g
                WHERE g.safra_id = s.id
            ), 0) AS lucro_liquido_estimado,
            (
                SELECT COUNT(*)
                FROM atividades a
                WHERE a.safra_id = s.id
            ) AS total_atividades
        FROM safras s
        WHERE s.id = ?
    """
    params = [safra_id]
    if produtor_id is not None:
        query += " AND s.produtor_id = ?"
        params.append(produtor_id)

    with closing(get_connection()) as conn:
        return conn.execute(query, params).fetchone()
