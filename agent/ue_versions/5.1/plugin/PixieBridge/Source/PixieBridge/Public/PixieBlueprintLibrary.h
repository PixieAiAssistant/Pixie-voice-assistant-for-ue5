#pragma once

#include "CoreMinimal.h"
#include "Kismet/BlueprintFunctionLibrary.h"
#include "PixieBlueprintLibrary.generated.h"

/**
 * Single, version-stable entry point used by the Pixie agent over Python Remote Execution.
 *
 *   unreal.PixieBlueprintLibrary.get_api_info()          -> JSON string
 *   unreal.PixieBlueprintLibrary.execute(request_json)   -> JSON string
 *
 * Request:  {"cmd": "<command>", ...command fields}
 * Response: {"ok": true, ...} or {"ok": false, "error": "...", "hints": [...]}
 *
 * The Python side never builds K2 nodes itself: every name (class, function, pin, variable)
 * is resolved here against real engine reflection data and rejected with suggestions when
 * it does not exist. This is what keeps the voice assistant from "inventing" Blueprint API.
 */
UCLASS()
class PIXIEBRIDGE_API UPixieBlueprintLibrary : public UBlueprintFunctionLibrary
{
	GENERATED_BODY()

public:
	UFUNCTION(BlueprintCallable, Category = "Pixie|Blueprint")
	static FString Execute(const FString& RequestJson);

	UFUNCTION(BlueprintPure, Category = "Pixie|Blueprint")
	static FString GetApiInfo();
};
