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
			"SubobjectDataInterface", // USubobjectDataSubsystem (components command; UE 5.0 Python handles lose DataPtr)
			"Json",
			"InputCore",      // FKey for input_key nodes
			"EnhancedInput",        // UInputAction
			"InputBlueprintNodes",  // UK2Node_EnhancedInputAction (enhanced_input nodes)
			"Slate",
			"SlateCore",
		});
	}
}
