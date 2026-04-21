cognitiveservices.ProjectConnection(
    "ai-gateway",
    account_name=account.name,
    project_name="fraud-detection",
    resource_group_name=rg.name,
    connection_name="apim-gateway",
    properties={
        "category": "ApiManagement",
        "authType": "AAD",
        "target": apim.gateway_url,         # *.azure-api.net FQDN only
        "isSharedToAll": True,
        "metadata": {"apimResourceId": apim.id},
    },
)
