from http import HTTPStatus

from fastapi import APIRouter

from tax_dom.auth.dependencies import CallerFirmUuidDep
from tax_dom.payments.commands import CreateBulkPaymentCommand
from tax_dom.payments.dependencies import BulkPaymentsServiceDep
from tax_dom.payments.dto import BulkPaymentDTO
from tax_dom.shared.error_handlers import ErrorDTO

router = APIRouter(tags=["payments"])


@router.post(
    "/bulk-payments",
    summary="Pay many firms at once",
    status_code=HTTPStatus.CREATED,
    responses={
        HTTPStatus.UNAUTHORIZED: {
            "model": ErrorDTO,
            "description": "The API key is missing or unknown.",
        },
        HTTPStatus.FORBIDDEN: {
            "model": ErrorDTO,
            "description": "The API key belongs to a firm other than the payer.",
        },
        HTTPStatus.UNPROCESSABLE_ENTITY: {
            "model": ErrorDTO,
            "description": "Denied: nothing was applied.",
        },
        HTTPStatus.SERVICE_UNAVAILABLE: {
            "model": ErrorDTO,
            "description": "The database is busy or unavailable.",
        },
    },
)
def create_bulk_payment(
    command: CreateBulkPaymentCommand,
    caller_firm_uuid: CallerFirmUuidDep,
    service: BulkPaymentsServiceDep,
) -> BulkPaymentDTO:
    """Apply all payments of the request, or none of them.

    The `X-API-Key` header must hold a key of the paying firm.

    On **201** the money has already moved: the payer is debited and every payee is credited.

    On **401** (`invalid_api_key`) the key is missing or unknown; on **403**
    (`payer_is_not_caller`) it belongs to a firm other than the payer. Nothing has changed.

    On **422** nothing has changed; `error_code` tells why:
    - `invalid_request`: the body is malformed;
    - `self_payment`: the payer is also a payee;
    - `unknown_firm`: `details.firm_uuids` lists the firms that do not exist;
    - `insufficient_funds`: the balance is below `details.required_amount`.

    On **503** with `database_busy` nothing was applied and the request can be repeated; with
    `database_unavailable` the outcome is unknown.
    """
    return service.create(command, caller_firm_uuid=caller_firm_uuid)
