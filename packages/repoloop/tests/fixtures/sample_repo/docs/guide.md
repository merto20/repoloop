# Architecture Guide

Overview of the sample repository.

## Authentication Flow

Tokens are verified in `src/auth/tokens.py` via `verify_token`.

## Worker Pipeline

Go workers and Rust engine coordinate background jobs.
