from alembic import context
from sqlalchemy import create_engine

from homemon.api.config import settings
from homemon.api.db import Base

if context.is_offline_mode():
    context.configure(
        url=settings.database_url, target_metadata=Base.metadata, literal_binds=True
    )
    with context.begin_transaction():
        context.run_migrations()
else:

    def migrate(connection):
        context.configure(
            connection=connection, target_metadata=Base.metadata, compare_type=True
        )
        with context.begin_transaction():
            context.run_migrations()

    if (connection := context.config.attributes.get("connection")) is not None:
        migrate(connection)
    else:
        with create_engine(settings.database_url).connect() as connection:
            migrate(connection)
