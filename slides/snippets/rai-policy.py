rai_policy = cognitiveservices.RaiPolicy(
    "rai-fraud-only",
    account_name=account.name,
    resource_group_name=rg.name,
    rai_policy_name="fraud-only",
    properties=cognitiveservices.RaiPolicyPropertiesArgs(
        base_policy_name="Microsoft.DefaultV2",
        mode="Blocking",
        content_filters=[
            *HIGH_SEVERITY_FILTERS,          # Hate, Sexual, Violence, Self-harm
            JAILBREAK_BLOCK,
            INDIRECT_ATTACK_BLOCK,
            PROTECTED_MATERIAL_BLOCK,
        ],
    ),
)
