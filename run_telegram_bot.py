"""Start the Telegram long-polling adapter."""

from liquidtrade.channels.router import MessageRouter
from liquidtrade.channels.telegram import TelegramAdapter
from liquidtrade.config import configure_logging, get_settings
from liquidtrade.database.db import Database
from liquidtrade.orchestrator.workflow import WorkflowOrchestrator
from liquidtrade.services.document_storage import DocumentStorage


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    database = Database(settings.database_path)
    workflow = WorkflowOrchestrator(
        database,
        DocumentStorage(settings.upload_dir, settings.max_upload_size_bytes),
    )
    workflow.initialize()
    router = MessageRouter(workflow, database)
    application = TelegramAdapter(
        router, settings.max_upload_size_bytes
    ).build_application()
    application.run_polling()


if __name__ == "__main__":
    main()
