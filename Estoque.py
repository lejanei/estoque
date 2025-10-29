
# app: estoque_roles_transfer_mysql_lotes_produto_minimo_pedido_del_lote_obrig.py
# Recursos: RBAC + Transferência + MySQL/SQLite + Lotes (OBRIGATÓRIO) + Produtos
# Dashboard: Abaixo do mínimo + Pedido de compra (CSV)
# Histórico: Exclusão de movimentações (ADMIN)
#
# Como rodar:
# pip install streamlit sqlalchemy pandas python-dateutil streamlit-authenticator pymysql python-dotenv
# streamlit run estoque_roles_transfer_mysql_lotes_produto_minimo_pedido_del_lote_obrig.py

import os
import datetime as dt
from dateutil import tz
from typing import Optional, List
from io import BytesIO

import streamlit as st
import pandas as pd
from sqlalchemy import (
    create_engine, Column, Integer, String, Float, DateTime, ForeignKey, Boolean, Text,
    func, select, case, text, inspect
)
from sqlalchemy.orm import declarative_base, relationship, Session, sessionmaker
from sqlalchemy.engine import Engine

import streamlit_authenticator as stauth

# ==== Secrets / .env support ====
try:
    from dotenv import load_dotenv
    load_dotenv()
except Exception:
    pass

# =========================
# Config / DB
# =========================
APP_TITLE = "📦 Controle de Estoque"
DB_URL = (
    #st.secrets.get("ESTOQUE_URL", None)
    os.environ.get("ESTOQUE_URL")
    or f"sqlite:///{os.environ.get('ESTOQUE_DB','estoque.db')}"
)
engine: Engine = create_engine(DB_URL, echo=False, future=True, pool_pre_ping=True, pool_recycle=3600)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
Base = declarative_base()

# =========================
# Auth with roles
# =========================
def build_authenticator():
    credentials = {
        "usernames": {
            "luciane": {
                "name": "Luciane Araujo",
                "password": "luaraujo2401", # senha123
                "role": "admin"
            },
            "aline": {
                "name": "Aline Corpa",
                "password": "alinecorpa123", # admin123
                "role": "operator"
            },
            "oper": {
                "name": "Operador",
                "password": "senha123", # admin123
                "role": "operator"
            },
            "leandro": {
                "name": "Leandro Janei",
                "password": "janei121924", # admin123
                "role": "admin"
            },
        }
    }
    authenticator = stauth.Authenticate(
        credentials,
        cookie_name="estoque_app_cookie",
        key="estoque_app_key",
        cookie_expiry_days=7
    )
    return authenticator, credentials

def get_role(credentials, username: str) -> str:
    try:
        return credentials["usernames"][username].get("role", "operator")
    except Exception:
        return "operator"

# =========================
# Models
# =========================
class Product(Base):
    __tablename__ = "products"
    id = Column(Integer, primary_key=True)
    code = Column(String(64), unique=True, nullable=False, index=True)
    name = Column(String(255), nullable=False, index=True)
    category = Column(String(128), nullable=True, index=True)
    unit = Column(String(16), nullable=False, default="un")
    min_stock = Column(Float, nullable=False, default=0.0)
    unit_cost = Column(Float, nullable=False, default=0.0)
    active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, nullable=False, default=func.now())
    updated_at = Column(DateTime, nullable=False, default=func.now(), onupdate=func.now())

    movements = relationship("Movement", back_populates="product", cascade="all, delete-orphan")


class Warehouse(Base):
    __tablename__ = "warehouses"
    id = Column(Integer, primary_key=True)
    code = Column(String(32), unique=True, nullable=False, index=True)
    name = Column(String(128), nullable=False)
    active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, nullable=False, default=func.now())

    movements = relationship("Movement", back_populates="warehouse")


class Movement(Base):
    __tablename__ = "movements"
    id = Column(Integer, primary_key=True)
    product_id = Column(Integer, ForeignKey("products.id"), nullable=False, index=True)
    warehouse_id = Column(Integer, ForeignKey("warehouses.id"), nullable=False, index=True)
    lot = Column(String(64), nullable=False, index=True)  # Lote OBRIGATÓRIO
    date = Column(DateTime, nullable=False, default=func.now(), index=True)
    mtype = Column(String(16), nullable=False)  # 'in', 'out', 'adjust'
    quantity = Column(Float, nullable=False)
    unit_cost = Column(Float, nullable=True)
    note = Column(Text, nullable=True)
    user = Column(String(64), nullable=True)

    product = relationship("Product", back_populates="movements")
    warehouse = relationship("Warehouse", back_populates="movements")


def init_db():
    Base.metadata.create_all(engine)

    # Migração leve: acrescentar colunas se faltarem
    insp = inspect(engine)
    if "movements" in insp.get_table_names():
        cols = {c["name"] for c in insp.get_columns("movements")}
        with engine.begin() as conn:
            if "warehouse_id" not in cols:
                conn.execute(text("ALTER TABLE movements ADD COLUMN warehouse_id INTEGER"))
            if "lot" not in cols:
                conn.execute(text("ALTER TABLE movements ADD COLUMN lot VARCHAR(64)"))
            # Força NOT NULL de lote logicamente (não dá para alterar facilmente em SQLite):
            if "lot" in cols:
                try:
                    conn.execute(text("UPDATE movements SET lot = 'SEMLOTE' WHERE lot IS NULL"))
                except Exception:
                    pass

    # Garante depósito padrão e backfill
    with SessionLocal() as s:
        default_wh = s.execute(select(Warehouse).where(Warehouse.code == "GERAL")).scalar_one_or_none()
        if default_wh is None:
            default_wh = Warehouse(code="GERAL", name="Depósito Geral", active=True)
            s.add(default_wh)
            s.commit()
        s.execute(text("UPDATE movements SET warehouse_id = :wid WHERE warehouse_id IS NULL"), {"wid": default_wh.id})
        s.commit()


# =========================
# Helpers
# =========================
@st.cache_data(ttl=60)
def get_now_local() -> dt.datetime:
    return dt.datetime.now(tz=tz.tzlocal())

def fmt_currency(v: float) -> str:
    try:
        return f"R$ {v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    except Exception:
        return str(v)

def list_warehouses(session: Session, only_active=True) -> List[Warehouse]:
    q = select(Warehouse).order_by(Warehouse.name.asc())
    if only_active:
        q = q.where(Warehouse.active == True)
    return session.execute(q).scalars().all()

def warehouse_selectbox(session: Session, label="Depósito", key=None, only_active=True) -> Optional[Warehouse]:
    whs = list_warehouses(session, only_active=only_active)
    if not whs:
        st.warning("Nenhum depósito cadastrado.")
        return None
    display = [f"[{w.code}] {w.name}" for w in whs]
    idx = st.selectbox(label, range(len(whs)), format_func=lambda i: display[i], key=key)
    return whs[idx]

def product_selectbox(session: Session, label="Produto", key=None, only_active=True) -> Optional[Product]:
    q = select(Product).order_by(Product.name.asc())
    if only_active:
        q = q.where(Product.active == True)
    prods = session.execute(q).scalars().all()
    if not prods:
        st.warning("Nenhum produto cadastrado.")
        return None
    display = [f"[{p.code}] {p.name}" for p in prods]
    idx = st.selectbox(label, range(len(prods)), format_func=lambda i: display[i], key=key)
    return prods[idx]

def movement_type_radio_with_transfer(key=None) -> str:
    return st.radio(
        "Tipo de movimento",
        options=[("Entrada", "in"), ("Saída", "out"), ("Ajuste", "adjust"), ("Transferência", "transfer")],
        format_func=lambda x: x[0],
        index=0,
        key=key,
        horizontal=True
    )[1]

def validate_positive(value: float, label="valor") -> bool:
    if value is None:
        st.error(f"{label.capitalize()} é obrigatório.")
        return False
    if value <= 0:
        st.error(f"{label.capitalize()} deve ser maior que zero.")
        return False
    return True

def compute_stock(session: Session, warehouse_id: Optional[int] = None) -> pd.DataFrame:
    mv = Movement; pr = Product
    signed_qty = case(
        (mv.mtype == "in", mv.quantity),
        (mv.mtype == "out", -mv.quantity),
        else_=mv.quantity
    )
    q = (
        select(
            mv.product_id.label("product_id"),
            func.sum(signed_qty).label("stock_qty"),
            func.sum(signed_qty * case((mv.unit_cost.isnot(None), mv.unit_cost), else_=pr.unit_cost)).label("stock_value_calc")
        )
        .join(pr, pr.id == mv.product_id)
        .group_by(mv.product_id)
    )
    if warehouse_id:
        q = q.where(mv.warehouse_id == warehouse_id)
    rows = session.execute(q).all()
    df_mv = pd.DataFrame(rows, columns=["product_id", "stock_qty", "stock_value_calc"]) if rows else pd.DataFrame(columns=["product_id","stock_qty","stock_value_calc"])
    products = session.execute(select(pr.id, pr.code, pr.name, pr.category, pr.unit, pr.min_stock, pr.unit_cost, pr.active)).all()
    df_prod = pd.DataFrame(products, columns=["id","code","name","category","unit","min_stock","unit_cost","active"])
    df = df_prod.merge(df_mv, left_on="id", right_on="product_id", how="left")
    df["stock_qty"] = df["stock_qty"].fillna(0.0)
    df["stock_value"] = df["stock_value_calc"].fillna(df["unit_cost"] * df["stock_qty"])
    df.drop(columns=["product_id","stock_value_calc"], inplace=True, errors="ignore")
    return df

def compute_stock_by_warehouse_lot(session: Session, warehouse_id: Optional[int] = None) -> pd.DataFrame:
    mv = Movement; pr = Product; wh = Warehouse
    signed_qty = case(
        (mv.mtype == "in", mv.quantity),
        (mv.mtype == "out", -mv.quantity),
        else_=mv.quantity
    )
    q = (
        select(
            pr.code.label("Código"),
            pr.name.label("Produto"),
            pr.category.label("Categoria"),
            pr.unit.label("Un"),
            wh.code.label("Depósito"),
            mv.lot.label("Lote"),
            func.sum(signed_qty).label("Estoque"),
            func.sum(signed_qty * case((mv.unit_cost.isnot(None), mv.unit_cost), else_=pr.unit_cost)).label("Valorização")
        )
        .join(pr, pr.id == mv.product_id)
        .join(wh, wh.id == mv.warehouse_id)
        .group_by(pr.code, pr.name, pr.category, pr.unit, wh.code, mv.lot)
    )
    if warehouse_id:
        q = q.where(mv.warehouse_id == warehouse_id)
    rows = session.execute(q).all()
    df = pd.DataFrame(rows, columns=["Código","Produto","Categoria","Un","Depósito","Lote","Estoque","Valorização"])
    if df.empty:
        return df
    df["Estoque"] = df["Estoque"].round(2)
    df["Valorização"] = df["Valorização"].round(2)
    return df

def stock_in_warehouse_lot(session: Session, product_id: int, warehouse_id: int, lot: Optional[str]) -> float:
    mv = Movement
    signed_qty = case(
        (mv.mtype == "in", mv.quantity),
        (mv.mtype == "out", -mv.quantity),
        else_=mv.quantity
    )
    q = select(func.coalesce(func.sum(signed_qty), 0.0)).where(mv.product_id == product_id).where(mv.warehouse_id == warehouse_id)
    if lot:
        q = q.where(mv.lot == lot)
    else:
        q = q.where(mv.lot == 'SEMLOTE')
    return float(session.execute(q).scalar_one())

# =========================
# UI Pages
# =========================
def page_dashboard(session: Session, role: str):
    st.subheader("Visão Geral")
    wh_filter = None
    with st.expander("Filtro de depósito", expanded=False):
        mode = st.radio("Exibir", ["Todos os depósitos", "Apenas um depósito"], index=0, horizontal=True)
        if mode == "Apenas um depósito":
            w = warehouse_selectbox(session, label="Selecione o depósito", key="dash_wh", only_active=True)
            wh_filter = w.id if w else None

    df = compute_stock(session, warehouse_id=wh_filter)
    total_itens = len(df)
    total_ativo = df[df["active"] == True].shape[0]
    total_qty = float(df["stock_qty"].sum()) if not df.empty else 0.0
    total_val = float(df["stock_value"].sum()) if not df.empty else 0.0

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Itens cadastrados", total_itens)
    c2.metric("Itens ativos", total_ativo)
    c3.metric("Quantidade total", f"{total_qty:,.2f}".replace(",", "X").replace(".", ",").replace("X","."))
    c4.metric("Valor do estoque", fmt_currency(total_val))

    st.divider()
    st.subheader("Estoque atual por produto")
    with st.expander("Filtros", expanded=False):
        cat = st.text_input("Filtrar por categoria (contém)")
        nome = st.text_input("Filtrar por nome (contém)")
        ativos = st.checkbox("Somente ativos", value=True, key="dash_filter_active")

    df_show = df.copy()
    if cat:
        df_show = df_show[df_show["category"].fillna("").str.contains(cat, case=False)]
    if nome:
        df_show = df_show[df_show["name"].fillna("").str.contains(nome, case=False)]
    if ativos:
        df_show = df_show[df_show["active"] == True]

    if df_show.empty:
        st.info("Sem produtos para exibir.")
    else:
        df_show = df_show.sort_values(["category","name"]).reset_index(drop=True)
        df_show["Estoque"] = df_show["stock_qty"].round(2).astype(float)
        df_show["Valorização"] = df_show["stock_value"].round(2).astype(float)
        df_show.rename(columns={
            "code":"Código", "name":"Produto", "category":"Categoria",
            "unit":"Un", "min_stock":"Estoque Mínimo", "unit_cost":"Custo Unit.",
            "active":"Ativo"
        }, inplace=True)
        st.dataframe(df_show[["Código","Produto","Categoria","Un","Estoque","Estoque Mínimo","Custo Unit.","Valorização","Ativo"]], use_container_width=True)

    # ================= "Abaixo do Estoque Mínimo" + pedido de compra =================
    st.divider()
    st.subheader("⚠️ Abaixo do Estoque Mínimo")
    df_below = df.copy()
    df_below = df_below[df_below["active"] == True]
    df_below = df_below[df_below["stock_qty"] < df_below["min_stock"]]

    if df_below.empty:
        st.success("Nenhum item abaixo do estoque mínimo ✅")
    else:
        df_below = df_below.assign(
            Deficit=(df_below["min_stock"] - df_below["stock_qty"]).round(2),
            SugestaoCompra=lambda d: (d["min_stock"] - d["stock_qty"]).clip(lower=0).round(2),
            TotalSugerido=lambda d: ((d["min_stock"] - d["stock_qty"]).clip(lower=0) * d["unit_cost"]).round(2)
        ).sort_values(["category","name"])

        view = df_below.rename(columns={
            "code":"Código","name":"Produto","category":"Categoria","unit":"Un",
            "stock_qty":"Estoque","min_stock":"Min.","unit_cost":"Custo Unit."
        })[["Código","Produto","Categoria","Un","Estoque","Min.","Deficit","Custo Unit.","SugestaoCompra","TotalSugerido"]]

        st.dataframe(view, use_container_width=True)

        # Botão de pedido de compra (CSV)
        with st.expander("📥 Gerar pedido de compra", expanded=True):
            arred = st.checkbox("Arredondar sugestão para inteiro", value=False, key="round_sugestao")
            out = view.copy()
            if arred:
                out["SugestaoCompra"] = out["SugestaoCompra"].round(0).astype(int)
                out["TotalSugerido"] = (out["SugestaoCompra"] * out["Custo Unit."]).round(2)
            out["Data Pedido"] = dt.date.today().isoformat()
            out = out.rename(columns={
                "SugestaoCompra": "Qtd Sugerida",
                "TotalSugerido": "Total (R$)"
            })

            # 👉 Excel em memória
            buffer = BytesIO()
            out.to_excel(buffer, index=False, sheet_name="Pedido")
            buffer.seek(0)
            st.download_button(
                "⬇️ Baixar pedido de compra (Excel)",
                data=buffer,
                file_name=f"pedido_compra_{dt.date.today().isoformat()}.xlsx",
                mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
def page_produtos(session: Session, role: str):
    st.subheader("Cadastro de Produtos")
    can_edit = role == "admin", "operator"

    with st.expander("➕ Novo produto", expanded=False):
        col1, col2, col3 = st.columns(3)
        with col1:
            code = st.text_input("Código*", placeholder="Ex.: 0001-ABC", disabled=not can_edit, key="new_code")
            name = st.text_input("Nome*", placeholder="Descrição do produto", disabled=not can_edit, key="new_name")
            unit = st.text_input("Unidade*", value="un", disabled=not can_edit, key="new_unit")
        with col2:
            category = st.text_input("Categoria", placeholder="Ex.: Matéria-prima", disabled=not can_edit, key="new_category")
            min_stock = st.number_input("Estoque mínimo", min_value=0.0, step=1.0, value=0.0, disabled=not can_edit, key="new_min_stock")
            unit_cost = st.number_input("Custo unitário (R$)", min_value=0.0, step=0.01, value=0.0, format="%.2f", disabled=not can_edit, key="new_unit_cost")
        with col3:
            active = st.checkbox("Ativo", value=True, disabled=not can_edit, key="new_active")
            if st.button("Salvar produto", type="primary", disabled=not can_edit, key="btn_save_new_prod"):
                if not code or not name or not unit:
                    st.error("Preencha os campos obrigatórios (Código, Nome, Unidade).")
                else:
                    exists = session.execute(select(Product).where(Product.code == code)).scalar_one_or_none()
                    if exists:
                        st.error("Já existe um produto com esse código.")
                    else:
                        p = Product(code=code.strip(), name=name.strip(), category=(category or None),
                                    unit=unit.strip(), min_stock=float(min_stock), unit_cost=float(unit_cost),
                                    active=bool(active))
                        session.add(p)
                        session.commit()
                        st.success(f"Produto '{p.name}' cadastrado!")

    st.divider()
    st.subheader("Editar / Desativar")
    prod = product_selectbox(session, label="Selecione um produto para editar", key="edit_prod", only_active=False)
    if prod:
        can_edit = role == "admin", "operator"
        e1, e2, e3 = st.columns(3)
        with e1:
            new_code = st.text_input("Código", value=prod.code, disabled=not can_edit, key=f"edit_code_{prod.id}")
            new_name = st.text_input("Nome", value=prod.name, disabled=not can_edit, key=f"edit_name_{prod.id}")
            new_unit = st.text_input("Unidade", value=prod.unit, disabled=not can_edit, key=f"edit_unit_{prod.id}")
        with e2:
            new_category = st.text_input("Categoria", value=prod.category or "", disabled=not can_edit, key=f"edit_category_{prod.id}")
            new_min = st.number_input("Estoque mínimo", min_value=0.0, step=1.0, value=float(prod.min_stock), disabled=not can_edit, key=f"edit_min_{prod.id}")
            new_cost = st.number_input("Custo unitário (R$)", min_value=0.0, step=0.01, value=float(prod.unit_cost), format="%.2f", disabled=not can_edit, key=f"edit_cost_{prod.id}")
        with e3:
            new_active = st.checkbox("Ativo", value=prod.active, disabled=not can_edit, key=f"prod_edit_active_{prod.id}")
            if st.button("Atualizar", type="primary", disabled=not can_edit, key=f"btn_update_{prod.id}"):
                if new_code != prod.code:
                    dupe = session.execute(select(Product).where(Product.code == new_code)).scalar_one_or_none()
                    if dupe:
                        st.error("Código já utilizado por outro produto.")
                        st.stop()
                prod.code = new_code.strip()
                prod.name = new_name.strip()
                prod.unit = new_unit.strip()
                prod.category = (new_category.strip() or None)
                prod.min_stock = float(new_min)
                prod.unit_cost = float(new_cost)
                prod.active = bool(new_active)
                session.commit()
                st.success("Produto atualizado!")

            if st.button("Excluir produto", type="secondary", disabled=not can_edit, key=f"btn_delete_{prod.id}"):
                session.delete(prod)
                session.commit()
                st.success("Produto excluído! (movimentações também removidas)")

def page_movimentos(session: Session, username: str, role: str):
    st.subheader("Lançar Movimentações")
    prod = product_selectbox(session, label="Produto", key="mov_prod", only_active=False)
    if not prod:
        st.stop()

    mtype = movement_type_radio_with_transfer(key="mtype")
    col_source, col_dest = st.columns(2)
    wh_src = wh_dst = None

    if mtype == "transfer":
        with col_source:
            wh_src = warehouse_selectbox(session, label="Depósito origem", key="mov_wh_src", only_active=True)
        with col_dest:
            wh_dst = warehouse_selectbox(session, label="Depósito destino", key="mov_wh_dst", only_active=True)
    else:
        with col_source:
            wh_src = warehouse_selectbox(session, label="Depósito", key="mov_wh", only_active=True)

    c1, c2, c3, c4 = st.columns(4)
    with c1:
        qty = st.number_input("Quantidade*", min_value=0.0, step=1.0, value=0.0, key="mov_qty")
    with c2:
        unit_cost = st.number_input("Custo unitário (opcional)", min_value=0.0, step=0.01, value=0.0, format="%.2f", key="mov_unit_cost")
    with c3:
        lot = st.text_input("Lote*", placeholder="Ex.: L2309A", key="mov_lot")
    with c4:
        when_date = st.date_input("Data", value=dt.date.today(), key="mov_date")
        when_time = st.time_input("Hora", value=dt.datetime.now().time().replace(microsecond=0), key="mov_time")

    note = st.text_area("Observação", key="mov_note")
    user = st.text_input("Usuário (opcional)", value=username or "", key="mov_user")

    if st.button("Lançar movimento", type="primary", key="btn_mov_add"):
        lot_norm = (lot or "").strip()
        if not lot_norm:
            st.error("Lote é obrigatório para todas as movimentações.")
            st.stop()

        if not validate_positive(qty, "quantidade"):
            st.stop()
        uc = float(unit_cost) if unit_cost and unit_cost > 0 else None
        when = dt.datetime.combine(when_date, when_time)

        if mtype == "transfer":
            if not wh_src or not wh_dst:
                st.error("Selecione origem e destino.")
                st.stop()
            if wh_src.id == wh_dst.id:
                st.error("Origem e destino não podem ser o mesmo depósito.")
                st.stop()
            saldo_origem = stock_in_warehouse_lot(session, prod.id, wh_src.id, lot_norm)
            if saldo_origem < qty:
                st.error(f"Saldo insuficiente em {wh_src.code} para o lote '{lot_norm}': disponível {saldo_origem:.2f} {prod.unit}.")
                st.stop()
            try:
                mv_out = Movement(product_id=prod.id, warehouse_id=wh_src.id, lot=lot_norm, mtype="out",
                                  quantity=float(qty), unit_cost=uc, note=f"Transferência p/ [{wh_dst.code}] {wh_dst.name}. {note or ''}".strip(),
                                  user=user or None, date=when)
                mv_in = Movement(product_id=prod.id, warehouse_id=wh_dst.id, lot=lot_norm, mtype="in",
                                 quantity=float(qty), unit_cost=uc, note=f"Transferência de [{wh_src.code}] {wh_src.name}. {note or ''}".strip(),
                                 user=user or None, date=when)
                session.add_all([mv_out, mv_in])
                session.commit()
                st.success("Transferência registrada!")
            except Exception as e:
                session.rollback()
                st.error(f"Erro ao registrar transferência: {e}")
        else:
            if not wh_src:
                st.error("Selecione o depósito.")
                st.stop()
            mv = Movement(product_id=prod.id, warehouse_id=wh_src.id, lot=lot_norm, mtype=mtype, quantity=float(qty),
                          unit_cost=uc, note=note or None, user=user or None, date=when)
            session.add(mv)
            session.commit()
            st.success("Movimentação registrada!")

    st.divider()
    st.subheader("Histórico de Movimentações")

    with st.expander("Filtros", expanded=False):
        start = st.date_input("Início", value=dt.date.today() - dt.timedelta(days=30), key="hist_start")
        end = st.date_input("Fim", value=dt.date.today(), key="hist_end")
        tipo = st.multiselect("Tipos", options=["in","out","adjust"], default=["in","out","adjust"], key="hist_tipo")
        whf = warehouse_selectbox(session, label="Filtrar depósito", key="hist_wh", only_active=False)
        texto = st.text_input("Busca (obs/usuário/produto/lote)", key="hist_busca")
        allow_delete = False
        if st.session_state.get("role") == "admin":
            allow_delete = st.checkbox("Habilitar exclusão de movimentações (ADMIN)", value=False, key="allow_del")

    mv = Movement; pr = Product; wh = Warehouse
    q = select(mv, pr, wh).join(pr, mv.product_id == pr.id).join(wh, mv.warehouse_id == wh.id)
    q = q.where(mv.date >= dt.datetime.combine(start, dt.time.min))
    q = q.where(mv.date <= dt.datetime.combine(end, dt.time.max))
    if tipo:
        q = q.where(mv.mtype.in_(tipo))
    if whf:
        q = q.where(mv.warehouse_id == whf.id)
    if texto:
        like = f"%{texto}%"
        q = q.where((mv.note.ilike(like)) | (mv.user.ilike(like)) | (pr.name.ilike(like)) | (pr.code.ilike(like)) | (wh.name.ilike(like)) | (wh.code.ilike(like)) | (mv.lot.ilike(like)))
    q = q.order_by(mv.date.desc()).limit(1000)
    rows = session.execute(q).all()
    if not rows:
        st.info("Sem movimentações no período.")
    else:
        for mvx, prx, whx in rows:
            with st.container(border=True):
                c1, c2, c3, c4 = st.columns([2,2,3,2])
                c1.write(f"**#{mvx.id} — {mvx.date.strftime('%d/%m/%Y %H:%M:%S')}**")
                c1.caption(f"{mvx.mtype.upper()} • Lote: `{mvx.lot}` • Usuário: {mvx.user or '-'}")
                c2.write(f"**{prx.code} — {prx.name}**")
                c2.caption(f"Qtd: {mvx.quantity:g} {prx.unit} • Custo: {mvx.unit_cost if mvx.unit_cost is not None else prx.unit_cost}")
                c3.write(f"**Depósito:** [{whx.code}] {whx.name}")
                c3.caption(f"Obs: {mvx.note or '-'}")
                if allow_delete and st.session_state.get("role") == "admin":
                    btn = c4.button("🗑️ Excluir", key=f"del_{mvx.id}")
                    if btn:
                        try:
                            session.delete(mvx)
                            session.commit()
                            st.success(f"Movimentação #{mvx.id} excluída.")
                            st.rerun()
                        except Exception as e:
                            session.rollback()
                            st.error(f"Erro ao excluir: {e}")

def page_estoque_por_deposito(session: Session):
    st.subheader("Estoque por Depósito (com Lotes)")
    c1, c2, c3 = st.columns([1,1,2])
    with c1:
        mode = st.radio("Exibir", ["Todos os depósitos", "Apenas um"], index=0, horizontal=True)
    with c2:
        wh = None
        if mode == "Apenas um":
            wh = warehouse_selectbox(session, label="Depósito", key="stock_wh_one", only_active=True)
    with c3:
        group_mode = st.radio("Agrupar por", ["Nome", "Código"], index=0, horizontal=True, key="group_mode")
    search = st.text_input("Filtrar por nome/código/lote (contém)")

    dfl = compute_stock_by_warehouse_lot(session, warehouse_id=(wh.id if wh else None))
    # ocultar lotes/produtos sem saldo
    dfl = dfl[dfl["Estoque"] > 0]    

    if dfl.empty:
        st.info("Sem estoque lançado.")
        return
    if search:
        like = search.lower()
        dfl = dfl[
            dfl["Produto"].str.lower().str.contains(like)
            | dfl["Código"].str.lower().str.contains(like)
            | dfl["Lote"].fillna("").str.lower().str.contains(like)
            | dfl["Depósito"].str.lower().str.contains(like)
        ]
    if group_mode == "Nome":
        dfl = dfl.sort_values(["Depósito","Produto","Lote","Código"])
    else:
        dfl = dfl.sort_values(["Depósito","Código","Lote","Produto"])

    st.dataframe(dfl, use_container_width=True)
    with st.expander("📥 Exportar", expanded=False):
        buffer = BytesIO()
    # garante colunas/ordem atuais do dfl
        dfl.to_excel(buffer, index=False, sheet_name="Estoque")
        buffer.seek(0)
        st.download_button(
            "Exportar Excel",
            data=buffer,
            file_name=f"estoque_por_deposito_lotes_{dt.date.today().isoformat()}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )

def page_relatorios(session: Session):
    st.subheader("Relatórios")
    with st.expander("Filtro de depósito", expanded=False):
        mode = st.radio("Exibir", ["Todos os depósitos", "Apenas um depósito"], index=0, horizontal=True)
        wh = None
        if mode == "Apenas um depósito":
            wh = warehouse_selectbox(session, label="Selecione o depósito", key="rel_wh", only_active=True)

    df = compute_stock(session, warehouse_id=(wh.id if wh else None))
    if df.empty:
        st.info("Cadastre produtos e movimentações para ver relatórios.")
        return

    colf1, colf2, colf3 = st.columns(3)
    with colf1:
        cat = st.text_input("Categoria contém")
    with colf2:
        nome = st.text_input("Nome contém")
    with colf3:
        ativos = st.checkbox("Somente ativos", value=True, key="report_filter_active")

    dfr = df.copy()
    if cat:
        dfr = dfr[dfr["category"].fillna("").str.contains(cat, case=False)]
    if nome:
        dfr = dfr[dfr["name"].fillna("").str.contains(nome, case=False)]
    if ativos:
        dfr = dfr[dfr["active"] == True]

    dfr = dfr.sort_values(["category","name"]).reset_index(drop=True)
    dfr["stock_qty"] = dfr["stock_qty"].round(2)
    dfr["stock_value"] = dfr["stock_value"].round(2)

    k1, k2 = st.columns(2)
    k1.metric("Quantidade total", f"{float(dfr['stock_qty'].sum()):,.2f}".replace(",", "X").replace(".", ",").replace("X","."))
    k2.metric("Valor total", fmt_currency(float(dfr["stock_value"].sum())))

    st.dataframe(dfr[["code","name","category","unit","stock_qty","min_stock","unit_cost","stock_value","active"]]
                 .rename(columns={
                    "code":"Código","name":"Produto","category":"Categoria","unit":"Un",
                    "stock_qty":"Estoque","min_stock":"Estoque Mínimo","unit_cost":"Custo Unit.",
                    "stock_value":"Valorização","active":"Ativo"
                 }), use_container_width=True)

def page_warehouses(session: Session, role: str):
    if role != "admin":
        st.warning("Acesso restrito a administradores.")
        return

    st.subheader("Depósitos")

    with st.expander("➕ Novo depósito", expanded=False):
        code = st.text_input("Código*", placeholder="Ex.: GER2")
        name = st.text_input("Nome*", placeholder="Ex.: Almoxarifado 2")
        if st.button("Salvar depósito", type="primary"):
            if not code or not name:
                st.error("Preencha código e nome.")
            else:
                dupe = session.execute(select(Warehouse).where(Warehouse.code == code)).scalar_one_or_none()
                if dupe:
                    st.error("Já existe um depósito com esse código.")
                else:
                    w = Warehouse(code=code.strip().upper(), name=name.strip(), active=True)
                    session.add(w)
                    session.commit()
                    st.success("Depósito cadastrado!")

    st.divider()
    st.subheader("Editar depósito")
    wh = warehouse_selectbox(session, label="Selecione um depósito", key="edit_wh", only_active=False)
    if wh:
        c1, c2, c3 = st.columns(3)
        with c1:
            new_code = st.text_input("Código", value=wh.code)
        with c2:
            new_name = st.text_input("Nome", value=wh.name)
        with c3:
            new_active = st.checkbox("Ativo", value=wh.active, key=f"wh_edit_active_{wh.id}")
            if st.button("Atualizar depósito", type="primary"):
                if new_code != wh.code:
                    dupe = session.execute(select(Warehouse).where(Warehouse.code == new_code)).scalar_one_or_none()
                    if dupe:
                        st.error("Código já utilizado por outro depósito.")
                        st.stop()
                wh.code = new_code.strip().upper()
                wh.name = new_name.strip()
                wh.active = bool(new_active)
                session.commit()
                st.success("Depósito atualizado!")

def page_admin_migration(session: Session, role: str):
    if role != "admin":
        st.warning("Acesso restrito a administradores.")
        return

    st.subheader("Migração / Banco de Dados")
    st.write("URL atual do banco:", f"`{DB_URL}`")

    st.markdown("""
**Migrar de SQLite para o banco atual**  
1. Informe o caminho do arquivo SQLite de origem (.db).  
2. Clique em **Carregar** para copiar registros de `products`, `warehouses` e `movements`.  
    """)
    src = st.text_input("Arquivo SQLite de origem (ex.: /caminho/estoque.db)", value=os.environ.get("ESTOQUE_DB","estoque.db"))
    if st.button("Carregar do SQLite (append)"):
        try:
            src_engine = create_engine(f"sqlite:///{src}", future=True)
            Base.metadata.create_all(engine)
            with src_engine.connect() as conn_src, engine.begin() as conn_dst:
                for table in ["products", "warehouses", "movements"]:
                    df = pd.read_sql_table(table, conn_src)
                    if not df.empty:
                        df.to_sql(table, conn_dst, if_exists="append", index=False)
            st.success("Migração concluída (append).")
        except Exception as e:
            st.error(f"Falha na migração: {e}")

# =========================
# App bootstrap
# =========================
st.set_page_config(page_title=APP_TITLE, layout="wide")
st.title(APP_TITLE)

# Init DB + migrations
init_db()

# Auth (new API style: session_state)
authenticator, creds = build_authenticator()
authenticator.login(location="main")
name = st.session_state.get("name")
auth_status = st.session_state.get("authentication_status")
username = st.session_state.get("username")
st.session_state["role"] = get_role(creds, username) if auth_status else "operator"

if auth_status is False:
    st.error("Usuário/senha inválidos.")
    st.stop()
elif auth_status is None:
    st.info("Entre com usuário e senha.")
    st.stop()

role = st.session_state["role"]

with st.sidebar:
    st.write(f"👤 {name}  •  `{role}`")
    authenticator.logout(location="sidebar")
    st.header("Navegação")
    pages = [ "Produtos", "Movimentações", "Estoque por Depósito"]
    if role == "admin":
        pages += ["Dashboard","Depósitos", "Relatórios", "Admin"]
    page = st.radio("Ir para", pages, index=0)
    st.caption("Desenvolvido By: Leandro Janei")

# DB session
session: Session = SessionLocal()

# Routes
if page == "Dashboard":
    page_dashboard(session, role=role)
elif page == "Produtos":
    page_produtos(session, role=role)
elif page == "Movimentações":
    page_movimentos(session, username=username, role=role)
elif page == "Estoque por Depósito":
    page_estoque_por_deposito(session)
elif page == "Relatórios":
    page_relatorios(session)
elif page == "Depósitos":
    page_warehouses(session, role=role)
else:
    page_admin_migration(session, role=role)
