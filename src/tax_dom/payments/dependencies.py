from typing import Annotated

from fastapi import Depends

from tax_dom.payments.infra.repository import PostgreSQLPaymentsRepository
from tax_dom.payments.service import BulkPaymentsService
from tax_dom.shared.dependencies import SessionDep


def get_bulk_payments_service(session: SessionDep) -> BulkPaymentsService:
    return BulkPaymentsService(
        repository=PostgreSQLPaymentsRepository(session), transactions=session
    )


type BulkPaymentsServiceDep = Annotated[BulkPaymentsService, Depends(get_bulk_payments_service)]
