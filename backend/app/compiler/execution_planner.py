
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Mapping

from app.compiler.context import (
    CompilationContext,
    CompilationError,
)

from app.compiler.schema_resolver import (
    SchemaResolver,
    pointer_to_path,
)

from app.models.mapping_config import (
    TransformationNode,
    SourceBinding,
    NodeBinding,
    LiteralBinding,
)


# ==================================================
# EXECUTION PLAN MODELS
# ==================================================


@dataclass(frozen=True)
class PlannedNode:
    """
    A transformation node enriched with dependency
    and execution information.

    This is an internal compiler representation,
    not a persisted configuration model.
    """

    node: TransformationNode

    execution_index: int

    dependency_level: int

    dependencies: tuple[str, ...]

    dependents: tuple[str, ...]

    source_fields: tuple[str, ...]

    handler_id: str

    @property
    def node_id(self) -> str:

        return self.node.id

    @property
    def operation(self) -> str:

        return self.node.operation

    @property
    def operation_version(self) -> int:

        return self.node.version

    @property
    def target(self) -> str | None:

        return self.node.target

    @property
    def is_intermediate(self) -> bool:

        return self.target is None

    @property
    def is_terminal(self) -> bool:

        return not self.dependents

    @property
    def is_shared(self) -> bool:

        return len(self.dependents) > 1


@dataclass(frozen=True)
class ExecutionPlan:
    """
    Validated execution plan for one MappingConfig.

    Nodes are stored in deterministic dependency order.
    """

    nodes: tuple[PlannedNode, ...]

    node_index: Mapping[str, PlannedNode]

    target_assignments: Mapping[str, str]

    required_source_fields: tuple[str, ...]

    execution_levels: tuple[tuple[str, ...], ...]

    @property
    def node_count(self) -> int:

        return len(self.nodes)

    @property
    def target_count(self) -> int:

        return len(self.target_assignments)

    @property
    def intermediate_count(self) -> int:

        return sum(
            node.is_intermediate
            for node in self.nodes
        )

    @property
    def shared_node_count(self) -> int:

        return sum(
            node.is_shared
            for node in self.nodes
        )

    @property
    def max_dependency_depth(self) -> int:

        return max(
            (
                node.dependency_level
                for node in self.nodes
            ),
            default=0,
        )

    def get_node(
        self,
        node_id: str,
    ) -> PlannedNode:

        node = self.node_index.get(node_id)

        if node is None:

            raise CompilationError(
                f"Node does not exist in execution "
                f"plan: {node_id!r}.",
                stage="execution_planning",
                node_id=node_id,
            )

        return node

    def get_target_node(
        self,
        target_pointer: str,
    ) -> PlannedNode:

        node_id = self.target_assignments.get(
            target_pointer
        )

        if node_id is None:

            raise CompilationError(
                f"No transformation assigned to "
                f"target: {target_pointer!r}.",
                stage="execution_planning",
                field_pointer=target_pointer,
            )

        return self.get_node(node_id)

    def get_execution_order(
        self,
    ) -> tuple[str, ...]:

        return tuple(
            node.node_id
            for node in self.nodes
        )

    def get_intermediate_nodes(
        self,
    ) -> tuple[PlannedNode, ...]:

        return tuple(
            node
            for node in self.nodes
            if node.is_intermediate
        )

    def get_target_nodes(
        self,
    ) -> tuple[PlannedNode, ...]:

        return tuple(
            node
            for node in self.nodes
            if not node.is_intermediate
        )

    def get_shared_nodes(
        self,
    ) -> tuple[PlannedNode, ...]:

        return tuple(
            node
            for node in self.nodes
            if node.is_shared
        )

    def to_dict(self) -> dict[str, Any]:
        """
        Diagnostic representation of the plan.

        Does not serialize transformation literal
        values or source record data.
        """

        return {
            "node_count": self.node_count,

            "target_count": self.target_count,

            "intermediate_count": (
                self.intermediate_count
            ),

            "shared_node_count": (
                self.shared_node_count
            ),

            "max_dependency_depth": (
                self.max_dependency_depth
            ),

            "execution_order": list(
                self.get_execution_order()
            ),

            "required_source_fields": list(
                self.required_source_fields
            ),

            "target_assignments": dict(
                self.target_assignments
            ),

            "execution_levels": [
                list(level)
                for level in self.execution_levels
            ],

            "nodes": [
                {
                    "node_id": node.node_id,

                    "operation": node.operation,

                    "operation_version": (
                        node.operation_version
                    ),

                    "handler_id": node.handler_id,

                    "execution_index": (
                        node.execution_index
                    ),

                    "dependency_level": (
                        node.dependency_level
                    ),

                    "dependencies": list(
                        node.dependencies
                    ),

                    "dependents": list(
                        node.dependents
                    ),

                    "source_fields": list(
                        node.source_fields
                    ),

                    "target": node.target,

                    "is_intermediate": (
                        node.is_intermediate
                    ),

                    "is_terminal": (
                        node.is_terminal
                    ),

                    "is_shared": node.is_shared,
                }
                for node in self.nodes
            ],
        }


# ==================================================
# EXECUTION PLANNER
# ==================================================


class ExecutionPlanner:
    """
    Constructs and validates a transformation
    dependency graph from a MappingConfig.

    Responsibilities:

    - Resolve transformation definitions.
    - Validate binding structure.
    - Resolve source and target field references.
    - Construct dependency relationships.
    - Detect circular dependencies.
    - Validate configured execution order.
    - Reject unused intermediate transformations.
    - Produce a deterministic execution plan.

    Does not resolve logical output types,
    execute transformations or generate PySpark.
    """

    def __init__(
        self,
        context: CompilationContext,
    ) -> None:

        self.context = context

        self.source_resolver = SchemaResolver(
            context.source_schema,
            schema_name="SourceConfig",
        )

        self.target_resolver = SchemaResolver(
            context.target_schema,
            schema_name="TargetConfig",
        )

    def _error(
        self,
        message: str,
        *,
        node: TransformationNode | None = None,
        field_pointer: str | None = None,
    ) -> CompilationError:

        return CompilationError(
            message,
            stage="execution_planning",

            node_id=(
                node.id
                if node is not None
                else None
            ),

            operation=(
                node.operation
                if node is not None
                else None
            ),

            field_pointer=field_pointer,
        )

    # --------------------------------------------------
    # Main planning entry point
    # --------------------------------------------------

    def build(self) -> ExecutionPlan:

        nodes = tuple(
            self.context.mapping_config.nodes
        )

        if not nodes:

            raise self._error(
                "MappingConfig contains no "
                "transformation nodes."
            )

        node_index = self._index_nodes(nodes)

        positions = {
            node.id: index
            for index, node in enumerate(nodes)
        }

        dependencies: dict[
            str,
            tuple[str, ...]
        ] = {}

        dependents: dict[
            str,
            list[str]
        ] = {
            node.id: []
            for node in nodes
        }

        node_source_fields: dict[
            str,
            tuple[str, ...]
        ] = {}

        handler_ids: dict[str, str] = {}

        required_source_fields: dict[
            str,
            None
        ] = {}

        target_assignments: dict[
            str,
            str
        ] = {}

        target_paths: dict[
            tuple[str, ...],
            str
        ] = {}

        # ----------------------------------------------
        # Step 1: Inspect each transformation node.
        # ----------------------------------------------

        for node in nodes:

            definition = self.context.get_operation(
                node.operation,
                node.version,
                node_id=node.id,
            )

            handler_ids[node.id] = (
                self.context.get_handler_id(
                    node.operation,
                    node.version,
                    node_id=node.id,
                )
            )

            node_dependencies, source_fields = (
                self._inspect_bindings(
                    node,
                    definition,
                    node_index,
                )
            )

            dependencies[node.id] = (
                node_dependencies
            )

            node_source_fields[node.id] = (
                source_fields
            )

            for dependency_id in node_dependencies:

                dependents[
                    dependency_id
                ].append(node.id)

            for pointer in source_fields:

                required_source_fields[
                    pointer
                ] = None

            if node.target is not None:

                self._register_target(
                    node,
                    target_assignments,
                    target_paths,
                )

        # ----------------------------------------------
        # Step 2: Validate the dependency graph.
        # ----------------------------------------------

        self._validate_acyclic(
            nodes,
            dependencies,
            dependents,
        )

        # ----------------------------------------------
        # Step 3: Enforce MappingConfig node ordering.
        # ----------------------------------------------

        self._validate_configured_order(
            nodes,
            dependencies,
            positions,
        )

        # ----------------------------------------------
        # Step 4: Validate output reachability.
        # ----------------------------------------------

        if not target_assignments:

            raise self._error(
                "MappingConfig contains no "
                "target assignments."
            )

        self._validate_output_reachability(
            nodes,
            dependencies,
            target_assignments,
        )

        # ----------------------------------------------
        # Step 5: Calculate dependency levels.
        # ----------------------------------------------

        levels = self._calculate_levels(
            nodes,
            dependencies,
        )

        execution_levels = (
            self._group_execution_levels(
                nodes,
                levels,
            )
        )

        # ----------------------------------------------
        # Step 6: Construct planned nodes.
        # ----------------------------------------------

        planned_nodes = tuple(
            PlannedNode(
                node=node,

                execution_index=index,

                dependency_level=(
                    levels[node.id]
                ),

                dependencies=(
                    dependencies[node.id]
                ),

                dependents=tuple(
                    dependents[node.id]
                ),

                source_fields=(
                    node_source_fields[node.id]
                ),

                handler_id=(
                    handler_ids[node.id]
                ),
            )

            for index, node in enumerate(nodes)
        )

        planned_node_index = {
            node.node_id: node
            for node in planned_nodes
        }

        return ExecutionPlan(
            nodes=planned_nodes,

            node_index=MappingProxyType(
                planned_node_index
            ),

            target_assignments=MappingProxyType(
                dict(target_assignments)
            ),

            required_source_fields=tuple(
                required_source_fields
            ),

            execution_levels=execution_levels,
        )

    # --------------------------------------------------
    # Node indexing
    # --------------------------------------------------

    def _index_nodes(
        self,
        nodes: tuple[TransformationNode, ...],
    ) -> dict[str, TransformationNode]:

        index: dict[
            str,
            TransformationNode
        ] = {}

        for node in nodes:

            if (
                not isinstance(node.id, str)
                or not node.id.strip()
            ):

                raise self._error(
                    "Transformation node has "
                    "an invalid ID.",
                    node=node,
                )

            if node.id in index:

                raise self._error(
                    f"Duplicate transformation "
                    f"node ID: {node.id!r}.",
                    node=node,
                )

            index[node.id] = node

        return index

    # --------------------------------------------------
    # Binding inspection
    # --------------------------------------------------

    def _inspect_bindings(
        self,
        node: TransformationNode,
        definition: dict[str, Any],
        node_index: dict[
            str,
            TransformationNode
        ],
    ) -> tuple[
        tuple[str, ...],
        tuple[str, ...],
    ]:

        ports = {
            port["id"]: port
            for port in definition["inputs"]
        }

        unknown_ports = set(
            node.bindings
        ).difference(ports)

        if unknown_ports:

            raise self._error(
                "Unknown transformation input ports: "
                + ", ".join(
                    sorted(unknown_ports)
                ),
                node=node,
            )

        dependencies: dict[str, None] = {}

        source_fields: dict[str, None] = {}

        # Registry port order is preserved.

        for port in definition["inputs"]:

            port_id = port["id"]

            bindings = node.bindings.get(
                port_id,
                [],
            )

            self._validate_port_cardinality(
                node,
                port,
                bindings,
            )

            for binding in bindings:

                if isinstance(
                    binding,
                    SourceBinding,
                ):

                    self._validate_source_binding(
                        node,
                        binding,
                    )

                    source_fields[
                        binding.ref
                    ] = None

                elif isinstance(
                    binding,
                    NodeBinding,
                ):

                    self._validate_node_binding(
                        node,
                        binding,
                        node_index,
                    )

                    dependencies[
                        binding.ref
                    ] = None

                elif isinstance(
                    binding,
                    LiteralBinding,
                ):

                    self._validate_literal_binding(
                        node,
                        port,
                    )

                else:

                    raise self._error(
                        "Unsupported transformation "
                        "binding type.",
                        node=node,
                    )

        return (
            tuple(dependencies),
            tuple(source_fields),
        )

    def _validate_port_cardinality(
        self,
        node: TransformationNode,
        port: dict[str, Any],
        bindings: list,
    ) -> None:

        port_id = port["id"]

        minimum = port["min_occurrences"]

        maximum = port["max_occurrences"]

        actual = len(bindings)

        if actual < minimum:

            raise self._error(
                f"Input port {port_id!r} requires "
                f"at least {minimum} binding(s); "
                f"received {actual}.",
                node=node,
            )

        if (
            maximum is not None
            and actual > maximum
        ):

            raise self._error(
                f"Input port {port_id!r} accepts "
                f"at most {maximum} binding(s); "
                f"received {actual}.",
                node=node,
            )

    def _validate_source_binding(
        self,
        node: TransformationNode,
        binding: SourceBinding,
    ) -> None:

        try:

            self.source_resolver.resolve(
                binding.ref
            )

        except CompilationError as error:

            raise self._error(
                f"Invalid source binding: "
                f"{error.message}",
                node=node,
                field_pointer=binding.ref,
            ) from error

    def _validate_node_binding(
        self,
        node: TransformationNode,
        binding: NodeBinding,
        node_index: dict[
            str,
            TransformationNode
        ],
    ) -> None:

        dependency_id = binding.ref

        if dependency_id == node.id:

            raise self._error(
                "Transformation cannot consume "
                "its own output.",
                node=node,
            )

        if dependency_id not in node_index:

            raise self._error(
                f"Referenced transformation node "
                f"does not exist: {dependency_id!r}.",
                node=node,
            )

    def _validate_literal_binding(
        self,
        node: TransformationNode,
        port: dict[str, Any],
    ) -> None:

        if not port.get(
            "allow_literal",
            False,
        ):

            raise self._error(
                f"Input port {port['id']!r} "
                "does not permit literal bindings.",
                node=node,
            )

    # --------------------------------------------------
    # Target assignment validation
    # --------------------------------------------------

    def _register_target(
        self,
        node: TransformationNode,
        target_assignments: dict[str, str],
        target_paths: dict[
            tuple[str, ...],
            str
        ],
    ) -> None:

        pointer = node.target

        try:

            field = self.target_resolver.resolve(
                pointer
            )

        except CompilationError as error:

            raise self._error(
                f"Invalid target assignment: "
                f"{error.message}",
                node=node,
                field_pointer=pointer,
            ) from error

        path = field.path

        if pointer in target_assignments:

            previous_node = (
                target_assignments[pointer]
            )

            raise self._error(
                f"Target field {pointer!r} is already "
                f"assigned by node {previous_node!r}.",
                node=node,
                field_pointer=pointer,
            )

        # Reject overlapping parent/child assignments.
        #
        # Example:
        #   #/properties/address
        #   #/properties/address/properties/city

        for existing_path, existing_node in (
            target_paths.items()
        ):

            if self._paths_overlap(
                path,
                existing_path,
            ):

                raise self._error(
                    "Overlapping target assignments "
                    f"between node {node.id!r} "
                    f"and node {existing_node!r}.",
                    node=node,
                    field_pointer=pointer,
                )

        target_assignments[pointer] = node.id

        target_paths[path] = node.id

    @staticmethod
    def _paths_overlap(
        first: tuple[str, ...],
        second: tuple[str, ...],
    ) -> bool:

        shared_length = min(
            len(first),
            len(second),
        )

        return (
            first[:shared_length]
            == second[:shared_length]
        )

    # --------------------------------------------------
    # Circular dependency detection
    # --------------------------------------------------

    def _validate_acyclic(
        self,
        nodes: tuple[TransformationNode, ...],
        dependencies: dict[
            str,
            tuple[str, ...]
        ],
        dependents: dict[
            str,
            list[str]
        ],
    ) -> None:
        """
        Kahn's algorithm.

        Used to verify that the dependency graph
        is acyclic.

        The resulting traversal is not used to
        silently reorder the MappingConfig.
        """

        in_degree = {
            node.id: len(
                dependencies[node.id]
            )
            for node in nodes
        }

        ready = deque(
            node.id
            for node in nodes
            if in_degree[node.id] == 0
        )

        processed = 0

        while ready:

            node_id = ready.popleft()

            processed += 1

            for dependent_id in dependents[
                node_id
            ]:

                in_degree[dependent_id] -= 1

                if in_degree[dependent_id] == 0:

                    ready.append(
                        dependent_id
                    )

        if processed != len(nodes):

            blocked_nodes = [
                node.id
                for node in nodes
                if in_degree[node.id] > 0
            ]

            raise self._error(
                "Circular transformation dependency "
                "detected. Nodes involved in or blocked "
                "by the cycle: "
                + ", ".join(blocked_nodes)
            )

    # --------------------------------------------------
    # Configured execution order
    # --------------------------------------------------

    def _validate_configured_order(
        self,
        nodes: tuple[TransformationNode, ...],
        dependencies: dict[
            str,
            tuple[str, ...]
        ],
        positions: dict[str, int],
    ) -> None:

        for node in nodes:

            current_position = positions[
                node.id
            ]

            for dependency_id in dependencies[
                node.id
            ]:

                dependency_position = positions[
                    dependency_id
                ]

                if (
                    dependency_position
                    >= current_position
                ):

                    raise self._error(
                        f"Node {node.id!r} references "
                        f"node {dependency_id!r} before "
                        "that dependency is available. "
                        "Referenced nodes must appear "
                        "earlier in MappingConfig.",
                        node=node,
                    )

    # --------------------------------------------------
    # Output reachability
    # --------------------------------------------------

    def _validate_output_reachability(
        self,
        nodes: tuple[TransformationNode, ...],
        dependencies: dict[
            str,
            tuple[str, ...]
        ],
        target_assignments: dict[str, str],
    ) -> None:
        """
        Traverse backwards from all target-producing
        nodes to discover every contributing node.

        Intermediate transformations that do not
        contribute to any target are rejected.
        """

        reachable: set[str] = set()

        pending = list(
            target_assignments.values()
        )

        while pending:

            node_id = pending.pop()

            if node_id in reachable:

                continue

            reachable.add(node_id)

            pending.extend(
                dependencies[node_id]
            )

        unused_nodes = [
            node.id
            for node in nodes
            if node.id not in reachable
        ]

        if unused_nodes:

            raise self._error(
                "Transformations do not contribute "
                "to any target field: "
                + ", ".join(unused_nodes)
            )

    # --------------------------------------------------
    # Dependency levels
    # --------------------------------------------------

    def _calculate_levels(
        self,
        nodes: tuple[TransformationNode, ...],
        dependencies: dict[
            str,
            tuple[str, ...]
        ],
    ) -> dict[str, int]:

        levels: dict[str, int] = {}

        for node in nodes:

            node_dependencies = dependencies[
                node.id
            ]

            if not node_dependencies:

                levels[node.id] = 0

            else:

                levels[node.id] = (
                    1 + max(
                        levels[dependency_id]

                        for dependency_id
                        in node_dependencies
                    )
                )

        return levels

    def _group_execution_levels(
        self,
        nodes: tuple[TransformationNode, ...],
        levels: dict[str, int],
    ) -> tuple[tuple[str, ...], ...]:

        grouped: dict[
            int,
            list[str]
        ] = {}

        for node in nodes:

            level = levels[node.id]

            grouped.setdefault(
                level,
                [],
            ).append(node.id)

        return tuple(
            tuple(grouped[level])

            for level in sorted(grouped)
        )
