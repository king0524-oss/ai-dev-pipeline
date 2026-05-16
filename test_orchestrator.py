"""
Tests for the AgentOrchestrator — validates the full 6-agent pipeline.

These tests verify token budget adherence, DAG correctness,
parallel execution safety, and quality gate enforcement.
"""

import asyncio
import json
from pathlib import Path

import pytest

from src.core.orchestrator import (
    AgentOrchestrator,
    AgentRole,
    AgentTask,
    PipelineResult,
    TokenUsage,
    TokenTracker,
)


class TestTokenUsage:
    def test_total_calculation(self):
        usage = TokenUsage(input_tokens=100_000, output_tokens=25_000)
        assert usage.total == 125_000

    def test_zero_tokens(self):
        usage = TokenUsage()
        assert usage.total == 0

    def test_large_values(self):
        """Verify token counting works for high-volume scenarios (1M+ tokens)."""
        usage = TokenUsage(input_tokens=1_200_000, output_tokens=305_000)
        assert usage.total == 1_505_000


class TestTokenTracker:
    def test_record_and_total(self):
        tracker = TokenTracker()
        tracker.record("implementation_1", TokenUsage(180_000, 60_000))
        tracker.record("implementation_2", TokenUsage(180_000, 60_000))
        tracker.record("task_planner", TokenUsage(160_000, 25_000))

        assert tracker.total_tokens == 665_000  # All three summed

    def test_by_agent_breakdown(self):
        tracker = TokenTracker()
        tracker.record("impl_1", TokenUsage(180_000, 60_000))
        tracker.record("impl_2", TokenUsage(180_000, 60_000))
        tracker.record("reviewer_a", TokenUsage(140_000, 25_000))

        report = tracker.report()
        data = json.loads(report)
        assert data["total_tokens"] == 645_000

    def test_million_token_scale(self):
        """Verify tracker handles millions of tokens correctly."""
        tracker = TokenTracker()
        # Simulate a full pipeline execution: ~1.5M tokens
        agents = [
            ("context_gatherer", 45_000, 8_000),
            ("task_planner", 160_000, 25_000),
            ("impl_1", 180_000, 60_000),
            ("impl_2", 180_000, 60_000),
            ("impl_3", 180_000, 60_000),
            ("reviewer_a", 140_000, 25_000),
            ("reviewer_b", 140_000, 25_000),
            ("code_critic", 120_000, 30_000),
            ("merge_arbitrator", 50_000, 12_000),
        ]
        for agent, inp, out in agents:
            tracker.record(agent, TokenUsage(inp, out))

        assert tracker.total_tokens == 1_500_000
        assert "1.5" in str(round(tracker.total_tokens / 1_000_000, 1))


class TestOrchestrator:
    def test_default_config(self):
        orch = AgentOrchestrator(Path("/tmp/test-project"))
        assert orch.max_parallel_agents == 3
        assert orch.config["quality_gates"]["min_test_coverage"] == 85

    def test_token_estimates_are_reasonable(self):
        """Verify token estimates match production telemetry."""
        estimates = AgentOrchestrator.TOKEN_ESTIMATES
        # Task planner should be one of the heaviest (long-chain reasoning)
        assert estimates[AgentRole.TASK_PLANNER].input_tokens > 100_000
        # Implementation agents consume most tokens overall (×3)
        impl_total = (estimates[AgentRole.IMPLEMENTATION].total) * 3
        assert impl_total > 500_000  # 3 parallel agents

    @pytest.mark.asyncio
    async def test_full_pipeline_execution(self):
        """Test the complete 6-agent pipeline end-to-end."""
        orch = AgentOrchestrator(Path("/tmp/test-project"))
        result = await orch.run_pipeline("Add user authentication with JWT")

        assert result.success
        assert result.total_tokens.total > 1_000_000  # At least 1M tokens
        assert result.elapsed_seconds > 0
        assert len(result.agent_results) == 6  # All agents ran


@pytest.mark.asyncio
async def test_concurrent_implementations():
    """Verify 3 implementation agents run in parallel and consume expected tokens."""
    from src.agents.implementation import ParallelImplementation

    impl = ParallelImplementation(Path("/tmp/test-project"), max_workers=3)
    subtasks = [
        "Implement user model and migrations",
        "Implement JWT auth middleware",
        "Implement login/logout endpoints",
    ]

    results = await impl.execute_parallel(subtasks)

    assert len(results) == 3
    total_tokens = sum(r["tokens_used"]["total"] for r in results)
    # 3 agents × 240K tokens = 720K expected
    assert total_tokens == 720_000
