memory = FoundryMemoryProvider(
    project_endpoint=os.environ["AZURE_AI_PROJECT_ENDPOINT"],
    credential=DefaultAzureCredential(),
    memory_store_name="fraud_ops_memory",
    scope=user_id,
    update_delay=0,
)

agent = Agent(client=chat_client, tools=[...], context_providers=[memory])
