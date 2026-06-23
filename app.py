from datetime import datetime, timedelta
from functools import wraps
import sqlite3

from flask import (
    Flask,
    abort,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

from database import (
    atualizar_atividade,
    atualizar_pin_produtor,
    atualizar_gasto,
    atualizar_safra,
    buscar_atividade,
    buscar_gasto,
    buscar_produtor_por_email,
    buscar_produtor_por_id,
    buscar_safra,
    criar_produtor,
    excluir_atividade,
    excluir_gasto,
    excluir_safra,
    init_db,
    inserir_atividade,
    inserir_gasto,
    inserir_safra,
    listar_atividades,
    listar_gastos,
    listar_safras,
    obter_resumo_safra,
)


def create_app():
    app = Flask(__name__)
    app.secret_key = "agrointeligente_chave_simples"
    app.config["PERMANENT_SESSION_LIFETIME"] = timedelta(days=30)

    init_db()
    register_template_filters(app)
    register_routes(app)
    return app


def parse_date(value):
    datetime.strptime(value, "%Y-%m-%d")
    return value


def parse_money(value):
    number = float(str(value).replace(",", "."))
    if number < 0:
        raise ValueError
    return number


def required_text(value):
    text = str(value).strip()
    if not text:
        raise ValueError
    return text


def required_email(value):
    email = required_text(value).lower()
    if "@" not in email or "." not in email.split("@")[-1]:
        raise ValueError
    return email


def required_pin(value):
    pin = required_text(value)
    if not (pin.isdigit() and len(pin) == 4):
        raise ValueError
    return pin


def produtor_logado_id():
    return session["produtor_id"]


def login_required(route_function):
    @wraps(route_function)
    def wrapper(*args, **kwargs):
        if "produtor_id" not in session:
            return redirect(url_for("login"))
        produtor = buscar_produtor_por_id(session["produtor_id"])
        if produtor is None or not produtor["pin_hash"]:
            session.clear()
            return redirect(url_for("login"))
        return route_function(*args, **kwargs)

    return wrapper


def parse_safra_id(value, produtor_id):
    safra_id = int(value)
    if buscar_safra(safra_id, produtor_id) is None:
        raise ValueError
    return safra_id


def get_active_safra():
    produtor_id = produtor_logado_id()
    safras = listar_safras(produtor_id)
    if not safras:
        session.pop("safra_ativa_id", None)
        return safras, None

    requested_id = request.args.get("safra_id", type=int)
    active_id = requested_id or session.get("safra_ativa_id")
    active = buscar_safra(active_id, produtor_id) if active_id else None

    if active is None:
        active = buscar_safra(safras[0]["id"], produtor_id)

    session["safra_ativa_id"] = active["id"]
    return safras, active


def register_template_filters(app):
    @app.template_filter("br_date")
    def br_date(value):
        if not value:
            return ""
        try:
            return datetime.strptime(str(value), "%Y-%m-%d").strftime("%d/%m/%Y")
        except ValueError:
            return value

    @app.template_filter("br_money")
    def br_money(value):
        number = float(value or 0)
        formatted = f"R$ {number:,.2f}"
        return formatted.replace(",", "X").replace(".", ",").replace("X", ".")


def register_routes(app):
    categorias_gasto = [
        "Adubo",
        "Sementes",
        "Combustível",
        "Agroquímicos",
        "Mão de obra",
        "Outros",
    ]
    tipos_atividade = [
        "Plantio",
        "Adubação",
        "Pulverização",
        "Colheita",
        "Manutenção",
    ]

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if "produtor_id" in session:
            return redirect(url_for("index"))

        if request.method == "POST":
            try:
                nome = required_text(request.form["nome"])
                email = required_email(request.form["email"])
                pin = required_pin(request.form["pin"])

                produtor = buscar_produtor_por_email(email)
                if produtor is None:
                    produtor = criar_produtor(
                        nome,
                        email,
                        generate_password_hash(pin),
                    )
                elif not produtor["pin_hash"]:
                    atualizar_pin_produtor(
                        produtor["id"],
                        generate_password_hash(pin),
                    )
                    produtor = buscar_produtor_por_email(email)
                elif not check_password_hash(produtor["pin_hash"], pin):
                    flash("PIN incorreto. Verifique o n\u00famero digitado.", "danger")
                    return render_template("login.html")

                session.clear()
                session["produtor_id"] = produtor["id"]
                session["produtor_nome"] = produtor["nome"]
                session["produtor_email"] = produtor["email"]
                session.permanent = request.form.get("manter_acesso") == "on"

                flash("Acesso realizado com sucesso.", "success")
                return redirect(url_for("index"))
            except KeyError:
                flash("Informe nome, e-mail e PIN para acessar.", "danger")
            except ValueError:
                flash("O PIN deve conter exatamente 4 n\u00fameros.", "danger")
            except sqlite3.Error:
                flash("N\u00e3o foi poss\u00edvel acessar agora. Tente novamente.", "danger")

        return render_template("login.html")

    @app.route("/logout")
    def logout():
        session.clear()
        return redirect(url_for("login"))

    @app.route("/")
    @login_required
    def index():
        safras, safra_ativa = get_active_safra()
        produtor_id = produtor_logado_id()
        resumo = (
            obter_resumo_safra(safra_ativa["id"], produtor_id)
            if safra_ativa
            else None
        )
        return render_template(
            "index.html",
            safras=safras,
            safra_ativa=safra_ativa,
            resumo=resumo,
        )

    @app.route("/safras", methods=["GET", "POST"])
    @login_required
    def safras():
        produtor_id = produtor_logado_id()
        if request.method == "POST":
            try:
                safra_id = inserir_safra(
                    produtor_id,
                    required_text(request.form["nome"]),
                    required_text(request.form["cultura"]),
                    required_text(request.form["ano"]),
                    parse_money(request.form["lucro_bruto_previsto"]),
                    request.form.get("observacao", "").strip(),
                )
                session["safra_ativa_id"] = safra_id
                flash("Safra cadastrada com sucesso.", "success")
                return redirect(url_for("safras"))
            except (KeyError, ValueError, sqlite3.Error):
                flash("Confira os dados informados para cadastrar a safra.", "danger")

        return render_template(
            "safras.html",
            safras=listar_safras(produtor_id),
            safra_edicao=None,
            safra_ativa_id=session.get("safra_ativa_id"),
        )

    @app.route("/safras/<int:safra_id>/editar", methods=["GET", "POST"])
    @login_required
    def editar_safra(safra_id):
        produtor_id = produtor_logado_id()
        safra = buscar_safra(safra_id, produtor_id)
        if safra is None:
            abort(404)

        if request.method == "POST":
            try:
                atualizar_safra(
                    safra_id,
                    required_text(request.form["nome"]),
                    required_text(request.form["cultura"]),
                    required_text(request.form["ano"]),
                    parse_money(request.form["lucro_bruto_previsto"]),
                    request.form.get("observacao", "").strip(),
                    produtor_id,
                )
                flash("Safra atualizada com sucesso.", "success")
                return redirect(url_for("safras"))
            except (KeyError, ValueError, sqlite3.Error):
                flash("Confira os dados informados para atualizar a safra.", "danger")

        return render_template(
            "safras.html",
            safras=listar_safras(produtor_id),
            safra_edicao=safra,
            safra_ativa_id=session.get("safra_ativa_id"),
        )

    @app.route("/safras/<int:safra_id>/selecionar", methods=["POST"])
    @login_required
    def selecionar_safra(safra_id):
        produtor_id = produtor_logado_id()
        if buscar_safra(safra_id, produtor_id) is None:
            abort(404)
        session["safra_ativa_id"] = safra_id
        return redirect(url_for("index"))

    @app.route("/safras/<int:safra_id>/excluir", methods=["POST"])
    @login_required
    def excluir_safra_route(safra_id):
        produtor_id = produtor_logado_id()
        if buscar_safra(safra_id, produtor_id) is None:
            abort(404)
        excluir_safra(safra_id, produtor_id)
        if session.get("safra_ativa_id") == safra_id:
            session.pop("safra_ativa_id", None)
        flash("Safra e seus registros vinculados foram excluídos.", "success")
        return redirect(url_for("safras"))

    @app.route("/gastos", methods=["GET", "POST"])
    @login_required
    def gastos():
        produtor_id = produtor_logado_id()
        safras_disponiveis = listar_safras(produtor_id)
        if request.method == "POST":
            try:
                inserir_gasto(
                    parse_safra_id(request.form["safra_id"], produtor_id),
                    parse_date(request.form["data"]),
                    required_text(request.form["categoria"]),
                    parse_money(request.form["valor"]),
                    request.form.get("descricao", "").strip(),
                )
                flash("Gasto cadastrado com sucesso.", "success")
                return redirect(url_for("gastos"))
            except (KeyError, ValueError, sqlite3.Error):
                flash("Confira os dados informados para cadastrar o gasto.", "danger")

        return render_template(
            "gastos.html",
            gastos=listar_gastos(produtor_id=produtor_id),
            categorias=categorias_gasto,
            safras=safras_disponiveis,
            gasto_edicao=None,
            safra_ativa_id=session.get("safra_ativa_id"),
        )

    @app.route("/gastos/<int:gasto_id>/editar", methods=["GET", "POST"])
    @login_required
    def editar_gasto(gasto_id):
        produtor_id = produtor_logado_id()
        gasto = buscar_gasto(gasto_id, produtor_id)
        if gasto is None:
            abort(404)

        if request.method == "POST":
            try:
                atualizar_gasto(
                    gasto_id,
                    parse_safra_id(request.form["safra_id"], produtor_id),
                    parse_date(request.form["data"]),
                    required_text(request.form["categoria"]),
                    parse_money(request.form["valor"]),
                    request.form.get("descricao", "").strip(),
                    produtor_id,
                )
                flash("Gasto atualizado com sucesso.", "success")
                return redirect(url_for("gastos"))
            except (KeyError, ValueError, sqlite3.Error):
                flash("Confira os dados informados para atualizar o gasto.", "danger")

        return render_template(
            "gastos.html",
            gastos=listar_gastos(produtor_id=produtor_id),
            categorias=categorias_gasto,
            safras=listar_safras(produtor_id),
            gasto_edicao=gasto,
            safra_ativa_id=session.get("safra_ativa_id"),
        )

    @app.route("/gastos/<int:gasto_id>/excluir", methods=["POST"])
    @login_required
    def excluir_gasto_route(gasto_id):
        produtor_id = produtor_logado_id()
        if buscar_gasto(gasto_id, produtor_id) is None:
            abort(404)
        excluir_gasto(gasto_id, produtor_id)
        flash("Gasto excluído com sucesso.", "success")
        return redirect(url_for("gastos"))

    @app.route("/atividades")
    @login_required
    def atividades_antigas():
        return redirect(url_for("atividades"))

    @app.route("/tarefas", methods=["GET", "POST"])
    @login_required
    def atividades():
        produtor_id = produtor_logado_id()
        safras_disponiveis = listar_safras(produtor_id)
        if request.method == "POST":
            try:
                inserir_atividade(
                    parse_safra_id(request.form["safra_id"], produtor_id),
                    parse_date(request.form["data"]),
                    required_text(request.form["tipo"]),
                    request.form.get("descricao", "").strip(),
                )
                flash("Tarefa cadastrada com sucesso.", "success")
                return redirect(url_for("atividades"))
            except (KeyError, ValueError, sqlite3.Error):
                flash("Confira os dados informados para cadastrar a tarefa.", "danger")

        return render_template(
            "atividades.html",
            atividades=listar_atividades(produtor_id=produtor_id),
            tipos=tipos_atividade,
            safras=safras_disponiveis,
            atividade_edicao=None,
            safra_ativa_id=session.get("safra_ativa_id"),
        )

    @app.route("/tarefas/<int:atividade_id>/editar", methods=["GET", "POST"])
    @login_required
    def editar_atividade(atividade_id):
        produtor_id = produtor_logado_id()
        atividade = buscar_atividade(atividade_id, produtor_id)
        if atividade is None:
            abort(404)

        if request.method == "POST":
            try:
                atualizar_atividade(
                    atividade_id,
                    parse_safra_id(request.form["safra_id"], produtor_id),
                    parse_date(request.form["data"]),
                    required_text(request.form["tipo"]),
                    request.form.get("descricao", "").strip(),
                    produtor_id,
                )
                flash("Tarefa atualizada com sucesso.", "success")
                return redirect(url_for("atividades"))
            except (KeyError, ValueError, sqlite3.Error):
                flash("Confira os dados informados para atualizar a tarefa.", "danger")

        return render_template(
            "atividades.html",
            atividades=listar_atividades(produtor_id=produtor_id),
            tipos=tipos_atividade,
            safras=listar_safras(produtor_id),
            atividade_edicao=atividade,
            safra_ativa_id=session.get("safra_ativa_id"),
        )

    @app.route("/tarefas/<int:atividade_id>/excluir", methods=["POST"])
    @login_required
    def excluir_atividade_route(atividade_id):
        produtor_id = produtor_logado_id()
        if buscar_atividade(atividade_id, produtor_id) is None:
            abort(404)
        excluir_atividade(atividade_id, produtor_id)
        flash("Tarefa excluída com sucesso.", "success")
        return redirect(url_for("atividades"))

    @app.route("/relatorios")
    @login_required
    def relatorios():
        safras, safra_ativa = get_active_safra()
        produtor_id = produtor_logado_id()
        resumo = (
            obter_resumo_safra(safra_ativa["id"], produtor_id)
            if safra_ativa
            else None
        )
        return render_template(
            "relatorios.html",
            safras=safras,
            safra_ativa=safra_ativa,
            resumo=resumo,
            gastos=(
                listar_gastos(safra_ativa["id"], produtor_id)
                if safra_ativa
                else []
            ),
            atividades=(
                listar_atividades(safra_ativa["id"], produtor_id)
                if safra_ativa
                else []
            ),
        )


app = create_app()


if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0", port=5000)
