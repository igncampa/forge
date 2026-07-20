---
id: BP-G-foundation
title: Foundation
type: foundation_blueprint
---

# Foundation Blueprint

## Foundation Summary

Shared technical decisions for **Demo Project**: deployable units, cross-cutting concerns, and conventions that feature blueprints compose.

## Infrastructure

- Web App (client)
- API Server
- Database

## Entry Points and Boundaries

- Browser clients talk only to the API Server
- Background jobs (if any) share domain models with the API Server

## System Contracts

### Key Contracts

- All authenticated endpoints require a valid session/token
- Errors return structured JSON with a human-readable message

## Architecture Decision Records

### ADR-001: Markdown-first specs

**Context:** Team needs living docs that agents and humans share.  
**Decision:** Keep requirements and blueprints as versioned markdown in the Forge vault.  
**Consequences:** Easy review in git; requires reindex after edits.
