using UnrealBuildTool;

public class PixieBridge : ModuleRules
{
	public PixieBridge(ReadOnlyTargetRules Target) : base(Target)
	{
		PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;

		PublicDependencyModuleNames.AddRange(new string[]
		{
			"Core",
			"CoreUObject",
			"Engine",
		});

		PrivateDependencyModuleNames.AddRange(new string[]
		{
			"UnrealEd",       // FBlueprintEditorUtils, FKismetEditorUtilities, FScopedTransaction
			"BlueprintGraph", // UK2Node_*, UEdGraphSchema_K2
			"Json",
			"InputCore",      // FKey for input_key nodes
			"Slate",
			"SlateCore",
		});
	}
}
