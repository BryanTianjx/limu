# Workflows

Delivery workflow definitions.

The workflows themselves live in `memassure.core.application.workflow`,
because a workflow is a composition of use cases and must not carry a
business rule of its own (MA-006, NEG-023).

This directory holds the *declarative* workflow definitions — the
customer-facing recipes that sequence the use cases for a particular
delivery engagement.
