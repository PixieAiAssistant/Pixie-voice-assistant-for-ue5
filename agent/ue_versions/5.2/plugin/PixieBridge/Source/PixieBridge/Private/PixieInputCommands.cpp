// Enhanced Input mapping commands (map_key / unmap_key / list_mappings) through UInputMappingContext.
//
// Why C++: in UE 5.0-5.2 FKey::KeyName is a private non-editable UPROPERTY, so Python cannot create a Key
// (unreal.Key() takes no arguments and set_editor_property("key_name") fails) and cannot read one back.
// C++ builds FKey(FName) directly, validates it and keeps the edit in one FAtomicEdit transaction.

#include "PixieCommands.h"

#include "EnhancedActionKeyMapping.h"
#include "InputAction.h"
#include "InputMappingContext.h"

#define LOCTEXT_NAMESPACE "PixieBridge"

using namespace Pixie;

namespace
{
FString InputAssetPath(const UObject* Object)
{
	if (!Object) return FString();
	FString Path = Object->GetPathName();
	int32 Dot = INDEX_NONE;
	if (Path.FindChar(TEXT('.'), Dot)) Path.LeftInline(Dot);
	return Path;
}

TArray<TSharedPtr<FJsonValue>> InputMappingsJson(const UInputMappingContext* Context)
{
	TArray<TSharedPtr<FJsonValue>> Rows;
	if (!Context) return Rows;
	for (const FEnhancedActionKeyMapping& Mapping : Context->GetMappings())
	{
		FPixieJson Row = MakeShared<FJsonObject>();
		const UInputAction* Action = Mapping.Action;
		if (Action) Row->SetStringField(TEXT("action"), InputAssetPath(Action));
		Row->SetStringField(TEXT("key"), Mapping.Key.ToString());
		Rows.Add(MakeShared<FJsonValueObject>(Row));
	}
	return Rows;
}
} // namespace

FPixieJson PixieCmd::Input(const FPixieJson& Req)
{
	const FString Cmd = Normalize(GetStr(Req, TEXT("action")));
	const bool bMap = Cmd == TEXT("mapkey");
	const bool bUnmap = Cmd == TEXT("unmapkey");
	const bool bList = Cmd == TEXT("listmappings");
	if (!bMap && !bUnmap && !bList)
	{
		return ErrorJson(FString::Printf(TEXT("unknown action '%s'"), *GetStr(Req, TEXT("action"))),
			{ TEXT("map_key"), TEXT("unmap_key"), TEXT("list_mappings") });
	}

	const FString ContextPath = GetStr(Req, TEXT("context"));
	UInputMappingContext* Context = Cast<UInputMappingContext>(ResolveAssetObject(ContextPath));
	if (!Context)
	{
		return ErrorJson(FString::Printf(TEXT("Input Mapping Context not found: %s (find it with ue_find_assets class_filter=InputMappingContext)"), *ContextPath));
	}
	if (bList)
	{
		FPixieJson Result = MakeOk();
		Result->SetStringField(TEXT("context"), InputAssetPath(Context));
		Result->SetArrayField(TEXT("mappings"), InputMappingsJson(Context));
		return Result;
	}

	const FString ActionPath = GetStr(Req, TEXT("action_path"));
	const UInputAction* Action = Cast<UInputAction>(ResolveAssetObject(ActionPath));
	if (!Action)
	{
		return ErrorJson(FString::Printf(TEXT("Input Action not found: %s (find it with ue_find_assets class_filter=InputAction)"), *ActionPath));
	}
	const FString KeyName = GetStr(Req, TEXT("key")).TrimStartAndEnd();
	const FName KeyFName(*KeyName);
	FKey Key{ KeyFName };
	if (!Key.IsValid())
	{
		static const TCHAR* Common[] = {
			TEXT("SpaceBar"), TEXT("LeftShift"), TEXT("LeftControl"), TEXT("E"), TEXT("F"), TEXT("Q"), TEXT("R"), TEXT("W"),
			TEXT("A"), TEXT("S"), TEXT("D"), TEXT("One"), TEXT("Two"), TEXT("Tab"), TEXT("Escape"), TEXT("Enter"),
			TEXT("LeftMouseButton"), TEXT("RightMouseButton"), TEXT("Gamepad_FaceButton_Bottom"), TEXT("Gamepad_LeftTrigger"),
			TEXT("Gamepad_RightShoulder"), TEXT("MouseX"), TEXT("MouseY"), TEXT("Mouse2D"),
		};
		TArray<FString> Suggestions;
		for (const TCHAR* Name : Common) Suggestions.Add(Name);
		return ErrorJson(FString::Printf(TEXT("unknown key '%s'. Real key names look like: %s"), *KeyName,
			*FString::Join(Suggestions, TEXT(", "))));
	}
	if (bMap)
	{
		for (const FEnhancedActionKeyMapping& Mapping : Context->GetMappings())
		{
			if (Mapping.Action == Action && Mapping.Key == Key)
			{
				return ErrorJson(TEXT("this key is already mapped to this action"));
			}
		}
	}

	{
		FAtomicEdit Edit(UndoTitle(Req, LOCTEXT("PixieInput", "Pixie: edit Input Mapping Context")));
		Context->Modify();
		if (bMap) Context->MapKey(Action, Key);
		else Context->UnmapKey(Action, Key);
		Context->MarkPackageDirty();
		Edit.Commit();
	}

	FPixieJson Result = MakeOk();
	Result->SetStringField(TEXT("context"), InputAssetPath(Context));
	if (bMap)
	{
		Result->SetStringField(TEXT("mapped"), Key.ToString());
		Result->SetStringField(TEXT("action"), InputAssetPath(Action));
	}
	Result->SetArrayField(TEXT("mappings"), InputMappingsJson(Context));
	return Result;
}
