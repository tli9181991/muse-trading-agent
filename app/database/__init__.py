from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import JSON, ForeignKey, String, create_engine, event, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

from app.config import defaults, env


class Base(DeclarativeBase):
    pass


class Record:
    id: Mapped[str] = mapped_column(String, primary_key=True)
    at: Mapped[str] = mapped_column(String, index=True)
    status: Mapped[str] = mapped_column(String, index=True)
    payload: Mapped[dict] = mapped_column(JSON)


MODEL_NAMES = """
MarketSession MarketBar MarketQuote NewsArticle MarketEvent EventArticleMapping
MarketTheme ThemeEventMapping ThemeStockMapping ResearchTask ResearchReport
ResearchSource Watchlist StrategySignal TradeProposal Order Fill Position
PortfolioSnapshot AgentRun TokenUsage ApplicationSetting AuditLog AlphaEvaluation
""".split()
RELATIONS = {
    "EventArticleMapping": {"event_id": "MarketEvent", "article_id": "NewsArticle"},
    "ThemeEventMapping": {"theme_id": "MarketTheme", "event_id": "MarketEvent"},
    "ThemeStockMapping": {"theme_id": "MarketTheme"},
    "ResearchTask": {"event_id": "MarketEvent"},
    "ResearchReport": {"task_id": "ResearchTask", "event_id": "MarketEvent"},
    "ResearchSource": {"report_id": "ResearchReport"},
    "TradeProposal": {"signal_id": "StrategySignal"},
    "Order": {"signal_id": "StrategySignal"},
    "AlphaEvaluation": {"theme_id": "MarketTheme"},
}


def model(name):
    links = {key: mapped_column(String, ForeignKey(f"{target.lower()}.id"), nullable=True, index=True)
             for key, target in RELATIONS.get(name, {}).items()}
    return type(name, (Record, Base), {"__tablename__": name.lower(), **links})


MODELS = {name: model(name) for name in MODEL_NAMES}


class Store:
    def __init__(self, url=None):
        url = url or env.database_url
        parsed = make_url(url)
        if not parsed.drivername.startswith("sqlite"):
            raise ValueError("This prototype requires SQLite")
        if parsed.database and parsed.database != ":memory:":
            Path(parsed.database).parent.mkdir(parents=True, exist_ok=True)
        self.engine = create_engine(url)

        @event.listens_for(self.engine, "connect")
        def setup(connection, _):
            connection.execute("PRAGMA busy_timeout=15000")
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA journal_mode=WAL")

    def migrate(self):
        with self.engine.begin() as connection:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            version = connection.exec_driver_sql("PRAGMA user_version").scalar()
            if version == 0:
                Base.metadata.create_all(connection)
                connection.exec_driver_sql("PRAGMA user_version=2")
            elif version == 1:
                for name, relations in RELATIONS.items():
                    table = name.lower()
                    for key, target in relations.items():
                        connection.exec_driver_sql(
                            f"ALTER TABLE {table} ADD COLUMN {key} VARCHAR REFERENCES {target.lower()}(id)")
                        connection.exec_driver_sql(
                            f"UPDATE {table} SET {key} = json_extract(payload, '$.{key}')")
                        connection.exec_driver_sql(f"CREATE INDEX ix_{table}_{key} ON {table} ({key})")
                connection.exec_driver_sql("PRAGMA user_version=2")
            elif version != 2:
                raise RuntimeError(f"Unsupported schema version {version}")

    @contextmanager
    def transaction(self, write=False):
        with Session(self.engine) as session, session.begin():
            session.execute(text("BEGIN IMMEDIATE" if write else "BEGIN"))
            yield Repository(session)


class Repository:
    def __init__(self, session):
        self.session = session

    def get(self, name, key):
        row = self.session.get(MODELS[name], key)
        return self.serialize(row) if row else None

    def list(self, name, limit=200, status=None):
        model = MODELS[name]
        query = select(model).order_by(model.at.desc(), model.id.desc())
        if status is not None:
            query = query.where(model.status == status)
        if limit is not None:
            query = query.limit(limit)
        return [self.serialize(row) for row in self.session.scalars(query)]

    @staticmethod
    def serialize(row):
        return {**row.payload, "id": row.id, "at": row.at, "status": row.status}

    def put(self, name, key, at, data, status="active"):
        payload = {k: v for k, v in data.items() if k not in ("id", "at", "status")}
        links = {field: payload.get(field) for field in RELATIONS.get(name, {})}
        if links:
            self.session.flush()
        self.session.merge(MODELS[name](id=key, at=at, status=status, payload=payload, **links))
        return {**payload, "id": key, "at": at, "status": status}

    def settings(self):
        from app.config import Settings

        row = self.get("ApplicationSetting", "settings")
        return Settings.model_validate(row["value"]) if row else defaults()
