# BountyPilot Tool Knowledge RAG

This directory contains reusable tool knowledge for the Qwen Worker.

The corpus is organized around capabilities, syntax, inputs, outputs, workflows, and evidence so the Worker can select and operate tools from retrieved knowledge rather than relying on memorized CLI details.

Authorization is not part of tool knowledge. BountyPilot's deterministic target authorization layer is the separate source of truth for whether a target belongs to the stored program scope.

The corpus can be expanded with versioned JSON documents. `source`, `version`, `source_type`, and `trust` are retained in the RAG index for provenance and retrieval ranking.
