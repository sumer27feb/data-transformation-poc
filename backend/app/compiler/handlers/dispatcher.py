
from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Iterable, Mapping

from app.compiler.context import (
    CompilationContext,
    CompilationError,
)

from app.compiler.handlers.base import (
    HandlerContext,
    HandlerResult,
    TransformationHandler,
    validate_handler_result,
)


# ==================================================
# DISPATCHER ERRORS
# ==================================================


DISPATCHER_STAGE = "handler_dispatch"


def dispatcher_error(
    message: str,
    *,
    context: HandlerContext | None = None,
) -> CompilationError:

    if context is None:

        return CompilationError(
            message,
            stage=DISPATCHER_STAGE,
        )

    return CompilationError(
        message,
        stage=DISPATCHER_STAGE,
        node_id=context.node_id,
        operation=context.operation,
        field_pointer=context.target,
    )


# ==================================================
# HANDLER ID VALIDATION
# ==================================================


def validate_handler_id(
    handler_id: str,
) -> None:

    if (
        not isinstance(handler_id, str)
        or not handler_id
        or handler_id != handler_id.strip()
    ):

        raise dispatcher_error(
            "Handler ID must be a non-empty "
            "string without surrounding whitespace."
        )


# ==================================================
# HANDLER REGISTRATION
# ==================================================


@dataclass(frozen=True)
class HandlerRegistration:
    """
    Associates a trusted registry handler ID
    with its Python implementation.

    Registration is performed explicitly by
    compiler-owned Python code.

    Handler IDs supplied through configuration
    are never evaluated as Python code or
    interpreted as import paths.
    """

    handler_id: str

    handler: TransformationHandler

    def __post_init__(self) -> None:

        validate_handler_id(
            self.handler_id
        )

        if not callable(self.handler):

            raise dispatcher_error(
                f"Handler '{self.handler_id}' "
                "must be callable."
            )


# ==================================================
# REGISTRY HANDLER REFERENCE
# ==================================================


@dataclass(frozen=True)
class RegistryHandlerReference:
    """
    Describes an enabled transformation and
    its required compiler handler.
    """

    operation_id: str

    operation_version: int

    handler_id: str

    def __post_init__(self) -> None:

        if (
            not isinstance(
                self.operation_id,
                str,
            )
            or not self.operation_id.strip()
        ):

            raise dispatcher_error(
                "Registry operation ID must "
                "be a non-empty string."
            )

        if (
            type(self.operation_version) is not int
            or self.operation_version < 1
        ):

            raise dispatcher_error(
                "Registry operation version "
                "must be a positive integer."
            )

        validate_handler_id(
            self.handler_id
        )

    def to_dict(self) -> dict[str, Any]:

        return {
            "operation_id": self.operation_id,
            "operation_version": (
                self.operation_version
            ),
            "handler_id": self.handler_id,
        }


# ==================================================
# HANDLER COVERAGE REPORT
# ==================================================


@dataclass(frozen=True)
class HandlerCoverageReport:
    """
    Describes implementation coverage against
    the enabled transformation registry.

    Coverage measures registered implementations,
    not runtime correctness.
    """

    operations: tuple[
        RegistryHandlerReference,
        ...
    ]

    registered_handler_ids: tuple[str, ...]

    def __post_init__(self) -> None:

        operations = tuple(
            self.operations
        )

        registered_ids = tuple(
            self.registered_handler_ids
        )

        for operation in operations:

            if not isinstance(
                operation,
                RegistryHandlerReference,
            ):

                raise dispatcher_error(
                    "Coverage operations must be "
                    "RegistryHandlerReference "
                    "instances."
                )

        for handler_id in registered_ids:

            validate_handler_id(
                handler_id
            )

        if len(registered_ids) != len(
            set(registered_ids)
        ):

            raise dispatcher_error(
                "Coverage report contains "
                "duplicate registered handler IDs."
            )

        operation_keys = [
            (
                operation.operation_id,
                operation.operation_version,
            )
            for operation in operations
        ]

        if len(operation_keys) != len(
            set(operation_keys)
        ):

            raise dispatcher_error(
                "Coverage report contains "
                "duplicate registry operations."
            )

        object.__setattr__(
            self,
            "operations",
            operations,
        )

        object.__setattr__(
            self,
            "registered_handler_ids",
            tuple(sorted(registered_ids)),
        )

    # ==============================================
    # REQUIRED HANDLERS
    # ==============================================

    @property
    def required_handler_ids(
        self,
    ) -> tuple[str, ...]:

        return tuple(
            sorted(
                {
                    operation.handler_id
                    for operation in self.operations
                }
            )
        )

    @property
    def required_handler_count(self) -> int:

        return len(
            self.required_handler_ids
        )

    # ==============================================
    # REGISTERED HANDLERS
    # ==============================================

    @property
    def registered_handler_count(self) -> int:

        return len(
            self.registered_handler_ids
        )

    # ==============================================
    # IMPLEMENTED HANDLERS
    # ==============================================

    @property
    def implemented_handler_ids(
        self,
    ) -> tuple[str, ...]:

        required = set(
            self.required_handler_ids
        )

        registered = set(
            self.registered_handler_ids
        )

        return tuple(
            sorted(
                required & registered
            )
        )

    @property
    def implemented_handler_count(self) -> int:

        return len(
            self.implemented_handler_ids
        )

    # ==============================================
    # MISSING HANDLERS
    # ==============================================

    @property
    def missing_handler_ids(
        self,
    ) -> tuple[str, ...]:

        required = set(
            self.required_handler_ids
        )

        registered = set(
            self.registered_handler_ids
        )

        return tuple(
            sorted(
                required - registered
            )
        )

    @property
    def missing_handler_count(self) -> int:

        return len(
            self.missing_handler_ids
        )

    # ==============================================
    # EXTRA HANDLERS
    # ==============================================

    @property
    def extra_handler_ids(
        self,
    ) -> tuple[str, ...]:

        required = set(
            self.required_handler_ids
        )

        registered = set(
            self.registered_handler_ids
        )

        return tuple(
            sorted(
                registered - required
            )
        )

    @property
    def extra_handler_count(self) -> int:

        return len(
            self.extra_handler_ids
        )

    # ==============================================
    # OPERATION COVERAGE
    # ==============================================

    @property
    def operation_count(self) -> int:

        return len(
            self.operations
        )

    @property
    def implemented_operations(
        self,
    ) -> tuple[
        RegistryHandlerReference,
        ...
    ]:

        registered = set(
            self.registered_handler_ids
        )

        return tuple(
            operation
            for operation in self.operations
            if operation.handler_id in registered
        )

    @property
    def missing_operations(
        self,
    ) -> tuple[
        RegistryHandlerReference,
        ...
    ]:

        registered = set(
            self.registered_handler_ids
        )

        return tuple(
            operation
            for operation in self.operations
            if operation.handler_id not in registered
        )

    @property
    def implemented_operation_count(self) -> int:

        return len(
            self.implemented_operations
        )

    @property
    def missing_operation_count(self) -> int:

        return len(
            self.missing_operations
        )

    @property
    def coverage_percentage(self) -> float:

        if self.operation_count == 0:

            return 100.0

        return (
            self.implemented_operation_count
            / self.operation_count
        ) * 100.0

    # ==============================================
    # COMPLETENESS
    # ==============================================

    @property
    def is_complete(self) -> bool:

        return self.missing_handler_count == 0

    @property
    def is_exact_match(self) -> bool:

        return (
            self.is_complete
            and self.extra_handler_count == 0
        )

    # ==============================================
    # DIAGNOSTICS
    # ==============================================

    def to_dict(self) -> dict[str, Any]:

        return {
            "operation_count": (
                self.operation_count
            ),

            "implemented_operation_count": (
                self.implemented_operation_count
            ),

            "missing_operation_count": (
                self.missing_operation_count
            ),

            "required_handler_count": (
                self.required_handler_count
            ),

            "registered_handler_count": (
                self.registered_handler_count
            ),

            "implemented_handler_count": (
                self.implemented_handler_count
            ),

            "missing_handler_count": (
                self.missing_handler_count
            ),

            "extra_handler_count": (
                self.extra_handler_count
            ),

            "coverage_percentage": round(
                self.coverage_percentage,
                2,
            ),

            "is_complete": self.is_complete,

            "is_exact_match": self.is_exact_match,

            "required_handler_ids": list(
                self.required_handler_ids
            ),

            "registered_handler_ids": list(
                self.registered_handler_ids
            ),

            "implemented_handler_ids": list(
                self.implemented_handler_ids
            ),

            "missing_handler_ids": list(
                self.missing_handler_ids
            ),

            "extra_handler_ids": list(
                self.extra_handler_ids
            ),

            "implemented_operations": [
                operation.to_dict()
                for operation
                in self.implemented_operations
            ],

            "missing_operations": [
                operation.to_dict()
                for operation
                in self.missing_operations
            ],
        }


# ==================================================
# HANDLER DISPATCHER
# ==================================================


class HandlerDispatcher:
    """
    Explicit dispatcher for trusted
    transformation implementations.

    Responsibilities:

    - Register trusted Python callables.
    - Reject duplicate handler registrations.
    - Resolve handler IDs.
    - Verify registry implementation coverage.
    - Invoke registered transformation handlers.
    - Validate returned handler results.
    - Preserve compilation error context.

    The dispatcher does not execute Spark,
    generate Python source code or access S3.
    """

    def __init__(
        self,
        handlers: Mapping[
            str,
            TransformationHandler,
        ] | None = None,
    ) -> None:

        self._handlers: dict[
            str,
            TransformationHandler,
        ] = {}

        self._sealed = False

        if handlers is not None:

            self.register_many(
                handlers
            )

    # ==============================================
    # DISPATCHER STATE
    # ==============================================

    @property
    def is_sealed(self) -> bool:

        return self._sealed

    @property
    def handler_count(self) -> int:

        return len(
            self._handlers
        )

    @property
    def handlers(
        self,
    ) -> Mapping[
        str,
        TransformationHandler,
    ]:

        return MappingProxyType(
            dict(self._handlers)
        )

    def get_handler_ids(
        self,
    ) -> tuple[str, ...]:

        return tuple(
            sorted(
                self._handlers
            )
        )

    # ==============================================
    # REGISTRATION STATE VALIDATION
    # ==============================================

    def _require_unsealed(
        self,
    ) -> None:

        if self._sealed:

            raise dispatcher_error(
                "Handler dispatcher is sealed. "
                "New registrations are not allowed."
            )

    # ==============================================
    # SINGLE HANDLER REGISTRATION
    # ==============================================

    def register(
        self,
        handler_id: str,
        handler: TransformationHandler,
    ) -> None:

        self._require_unsealed()

        registration = HandlerRegistration(
            handler_id=handler_id,
            handler=handler,
        )

        self.register_many(
            (registration,)
        )

    # ==============================================
    # MULTIPLE HANDLER REGISTRATION
    # ==============================================

    def register_many(
        self,
        handlers: (
            Mapping[
                str,
                TransformationHandler,
            ]
            | Iterable[
                HandlerRegistration
            ]
        ),
    ) -> None:
        """
        Register a group of handlers atomically.

        If any registration is invalid or
        duplicated, none of the supplied
        registrations are committed.
        """

        self._require_unsealed()

        registrations = (
            self._normalize_registrations(
                handlers
            )
        )

        pending: dict[
            str,
            TransformationHandler,
        ] = {}

        for registration in registrations:

            handler_id = (
                registration.handler_id
            )

            if handler_id in self._handlers:

                raise dispatcher_error(
                    f"Handler '{handler_id}' "
                    "is already registered."
                )

            if handler_id in pending:

                raise dispatcher_error(
                    f"Duplicate handler ID "
                    f"'{handler_id}' in "
                    "registration batch."
                )

            pending[handler_id] = (
                registration.handler
            )

        self._handlers.update(
            pending
        )

    def _normalize_registrations(
        self,
        handlers: (
            Mapping[
                str,
                TransformationHandler,
            ]
            | Iterable[
                HandlerRegistration
            ]
        ),
    ) -> tuple[
        HandlerRegistration,
        ...
    ]:

        if isinstance(
            handlers,
            Mapping,
        ):

            return tuple(
                HandlerRegistration(
                    handler_id=handler_id,
                    handler=handler,
                )
                for handler_id, handler
                in handlers.items()
            )

        if isinstance(
            handlers,
            (str, bytes),
        ):

            raise dispatcher_error(
                "Handler registrations must "
                "be a mapping or iterable of "
                "HandlerRegistration instances."
            )

        try:

            registrations = tuple(
                handlers
            )

        except TypeError as error:

            raise dispatcher_error(
                "Handler registrations must "
                "be iterable."
            ) from error

        for registration in registrations:

            if not isinstance(
                registration,
                HandlerRegistration,
            ):

                raise dispatcher_error(
                    "Invalid handler registration. "
                    "Expected HandlerRegistration."
                )

        return registrations

    # ==============================================
    # HANDLER LOOKUP
    # ==============================================

    def has_handler(
        self,
        handler_id: str,
    ) -> bool:

        validate_handler_id(
            handler_id
        )

        return (
            handler_id in self._handlers
        )

    def get_handler(
        self,
        handler_id: str,
    ) -> TransformationHandler:

        validate_handler_id(
            handler_id
        )

        if handler_id not in self._handlers:

            raise dispatcher_error(
                f"No implementation registered "
                f"for handler '{handler_id}'."
            )

        return self._handlers[
            handler_id
        ]

    # ==============================================
    # REGISTRY HANDLER DISCOVERY
    # ==============================================

    def get_registry_references(
        self,
        context: CompilationContext,
    ) -> tuple[
        RegistryHandlerReference,
        ...
    ]:
        """
        Discover required handler IDs from
        enabled registry operations.

        CompilationContext remains responsible
        for registry version and operation
        resolution.
        """

        if not isinstance(
            context,
            CompilationContext,
        ):

            raise dispatcher_error(
                "Registry coverage requires "
                "a CompilationContext instance."
            )

        references = []

        try:

            operations = (
                context.get_enabled_operations()
            )

            for operation in operations:

                operation_id = operation["id"]

                operation_version = (
                    operation["version"]
                )

                handler_id = (
                    context.get_handler_id(
                        operation_id,
                        operation_version,
                    )
                )

                references.append(
                    RegistryHandlerReference(
                        operation_id=operation_id,
                        operation_version=(
                            operation_version
                        ),
                        handler_id=handler_id,
                    )
                )

        except CompilationError:

            raise

        except (
            KeyError,
            TypeError,
            ValueError,
        ) as error:

            raise dispatcher_error(
                "Unable to resolve enabled "
                f"registry handlers: {error}"
            ) from error

        return tuple(
            sorted(
                references,
                key=lambda item: (
                    item.operation_id,
                    item.operation_version,
                ),
            )
        )

    # ==============================================
    # COVERAGE ANALYSIS
    # ==============================================

    def get_coverage(
        self,
        context: CompilationContext,
    ) -> HandlerCoverageReport:

        references = (
            self.get_registry_references(
                context
            )
        )

        return HandlerCoverageReport(
            operations=references,
            registered_handler_ids=(
                self.get_handler_ids()
            ),
        )

    # ==============================================
    # COVERAGE VALIDATION
    # ==============================================

    def validate_coverage(
        self,
        context: CompilationContext,
        *,
        reject_extra: bool = True,
    ) -> HandlerCoverageReport:
        """
        Require every enabled registry
        operation to have an implementation.

        By default, also reject registered
        handler IDs that are not required
        by the active registry.
        """

        if type(reject_extra) is not bool:

            raise dispatcher_error(
                "reject_extra must be a Boolean."
            )

        report = self.get_coverage(
            context
        )

        errors = []

        if not report.is_complete:

            errors.append(
                f"{report.missing_handler_count} "
                "required handler implementations "
                "are missing: "
                + ", ".join(
                    report.missing_handler_ids
                )
            )

        if (
            reject_extra
            and report.extra_handler_count > 0
        ):

            errors.append(
                f"{report.extra_handler_count} "
                "registered handlers are not "
                "required by the active registry: "
                + ", ".join(
                    report.extra_handler_ids
                )
            )

        if errors:

            raise dispatcher_error(
                "Handler coverage validation "
                "failed. "
                + "; ".join(errors)
            )

        return report

    # ==============================================
    # DISPATCHER SEALING
    # ==============================================

    def seal(
        self,
        context: CompilationContext,
        *,
        reject_extra: bool = True,
    ) -> HandlerCoverageReport:
        """
        Validate registry coverage and prevent
        further handler registrations.

        An incomplete dispatcher cannot be sealed.

        If coverage validation fails, the
        dispatcher's current state is unchanged.
        """

        report = self.validate_coverage(
            context,
            reject_extra=reject_extra,
        )

        self._sealed = True

        return report

    # ==============================================
    # HANDLER INVOCATION
    # ==============================================

    def dispatch(
        self,
        context: HandlerContext,
    ) -> HandlerResult:
        """
        Invoke the implementation selected by
        the validated transformation node.

        Handler IDs are resolved exclusively
        through the trusted registration table.
        """

        if not isinstance(
            context,
            HandlerContext,
        ):

            raise dispatcher_error(
                "Handler dispatch requires "
                "a HandlerContext instance."
            )

        handler_id = context.handler_id

        try:

            handler = self.get_handler(
                handler_id
            )

        except CompilationError as error:

            raise dispatcher_error(
                str(error),
                context=context,
            ) from error

        try:

            result = handler(
                context
            )

        except CompilationError as error:

            self._raise_contextual_error(
                error,
                context,
            )

        except Exception as error:

            raise dispatcher_error(
                f"Handler '{handler_id}' raised "
                f"an unexpected "
                f"{type(error).__name__}: "
                f"{error}",
                context=context,
            ) from error

        # A handler may construct HandlerResult
        # directly instead of using context.result().
        #
        # Therefore, every returned result is
        # independently validated here.

        try:

            validate_handler_result(
                context,
                result,
            )

        except CompilationError as error:

            self._raise_contextual_error(
                error,
                context,
            )

        except Exception as error:

            raise dispatcher_error(
                f"Unable to validate result "
                f"from handler '{handler_id}': "
                f"{error}",
                context=context,
            ) from error

        return result

    # ==============================================
    # ERROR CONTEXT PRESERVATION
    # ==============================================

    @staticmethod
    def _raise_contextual_error(
        error: CompilationError,
        context: HandlerContext,
    ) -> None:
        """
        Preserve the original compilation stage
        while attaching missing node context.

        Errors already containing matching
        context are propagated unchanged.

        Errors referencing a different node
        or operation are treated as handler
        contract violations.
        """

        if (
            error.node_id is not None
            and error.node_id != context.node_id
        ):

            raise dispatcher_error(
                "Handler raised a compilation "
                "error referencing an incorrect "
                "transformation node.",
                context=context,
            ) from error

        if (
            error.operation is not None
            and error.operation != context.operation
        ):

            raise dispatcher_error(
                "Handler raised a compilation "
                "error referencing an incorrect "
                "transformation operation.",
                context=context,
            ) from error

        if (
            error.node_id == context.node_id
            and error.operation == context.operation
            and (
                error.field_pointer is not None
                or context.target is None
            )
        ):

            raise error

        raise CompilationError(
            str(error),
            stage=error.stage,
            node_id=context.node_id,
            operation=context.operation,
            field_pointer=(
                error.field_pointer
                if error.field_pointer is not None
                else context.target
            ),
        ) from error


# ==================================================
# DISPATCHER FACTORY
# ==================================================


def create_dispatcher(
    handlers: (
        Mapping[
            str,
            TransformationHandler,
        ]
        | Iterable[
            HandlerRegistration
        ]
        | None
    ) = None,
    *,
    context: CompilationContext | None = None,
    require_complete: bool = False,
    reject_extra: bool = True,
) -> HandlerDispatcher:
    """
    Create a dispatcher from explicitly
    supplied trusted handler implementations.

    During incremental handler development,
    partial registration is permitted.

    For production compilation, supply a
    CompilationContext and require_complete=True
    to validate full registry coverage and
    seal the dispatcher.
    """

    if type(require_complete) is not bool:

        raise dispatcher_error(
            "require_complete must be a Boolean."
        )

    if type(reject_extra) is not bool:

        raise dispatcher_error(
            "reject_extra must be a Boolean."
        )

    if (
        context is not None
        and not isinstance(
            context,
            CompilationContext,
        )
    ):

        raise dispatcher_error(
            "Dispatcher factory requires "
            "a valid CompilationContext."
        )

    if (
        require_complete
        and context is None
    ):

        raise dispatcher_error(
            "Complete handler registration "
            "requires a CompilationContext."
        )

    dispatcher = HandlerDispatcher()

    if handlers is not None:

        dispatcher.register_many(
            handlers
        )

    if require_complete:

        dispatcher.seal(
            context,
            reject_extra=reject_extra,
        )

    return dispatcher
