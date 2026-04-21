foundry.AgentV2ToolArgs(
    type="memory_search",
    memory_search=foundry.AgentV2ToolMemorySearchArgs(
        memory_store_name="fraud_ops_memory",
        scope="{{$userId}}",
        update_delay=300,
    ),
)
