// Blueprint component commands (list / add / remove / rename / attach) through USubobjectDataSubsystem.
//
// Why C++: UE 5.0's Python bindings copy FSubobjectDataHandle through reflection and drop its non-reflected
// TSharedPtr<FSubobjectData>, so every handle returned to Python and passed back (add_new_subobject, rename_subobject,
// delete_subobject, attach_subobject) is invalid. In C++ the handles stay native, the edit is one atomic transaction,
// and the JSON shape matches what the Python SubobjectData path returned (ue_blueprint_tools.COMPONENTS_SCRIPT).

#include "PixieCommands.h"

#include "Components/ActorComponent.h"
#include "Engine/Blueprint.h"
#include "Engine/Engine.h"
#include "Kismet2/BlueprintEditorUtils.h"
#include "Kismet2/KismetEditorUtilities.h"
#include "SubobjectData.h"
#include "SubobjectDataHandle.h"
#include "SubobjectDataSubsystem.h"

#define LOCTEXT_NAMESPACE "PixieBridge"

using namespace Pixie;

namespace
{
FString CompName(const FSubobjectData* Data)
{
	if (!Data) return FString();
	FString Name = Data->GetVariableName().ToString();
	if (Name.IsEmpty()) Name = Data->GetDisplayName().ToString();
	if (Name.IsEmpty())
	{
		if (const UObject* Obj = Data->GetObject())
		{
			Name = Obj->GetName();
		}
	}
	return Name;
}

FString CompClass(const FSubobjectData* Data)
{
	const UObject* Obj = Data ? Data->GetObject() : nullptr;
	return (Obj && Obj->GetClass()) ? Obj->GetClass()->GetName() : FString(TEXT("?"));
}

FString CompParent(const FSubobjectData* Data)
{
	if (!Data) return FString();
	if (const FSubobjectData* Parent = Data->GetParentData())
	{
		if (!Parent->IsActor()) return CompName(Parent);
	}
	return FString();
}

TArray<FString> CompNames(const TArray<FSubobjectDataHandle>& Handles)
{
	TArray<FString> Names;
	for (const FSubobjectDataHandle& Handle : Handles)
	{
		const FSubobjectData* Data = Handle.GetData();
		if (Data && !Data->IsActor()) Names.Add(CompName(Data));
	}
	return Names;
}

FSubobjectDataHandle FindComponent(const TArray<FSubobjectDataHandle>& Handles, const FString& InName)
{
	const FString Key = Normalize(InName);
	if (Key.IsEmpty()) return FSubobjectDataHandle::InvalidHandle;
	for (const FSubobjectDataHandle& Handle : Handles)
	{
		const FSubobjectData* Data = Handle.GetData();
		if (!Data || Data->IsActor()) continue;
		if (Normalize(CompName(Data)) == Key) return Handle;
	}
	return FSubobjectDataHandle::InvalidHandle;
}

void SetComponentsJson(FPixieJson Obj, const TArray<FSubobjectDataHandle>& Handles)
{
	TArray<TSharedPtr<FJsonValue>> Rows;
	for (const FSubobjectDataHandle& Handle : Handles)
	{
		const FSubobjectData* Data = Handle.GetData();
		if (!Data || Data->IsActor()) continue;
		FPixieJson J = MakeShared<FJsonObject>();
		J->SetStringField(TEXT("name"), CompName(Data));
		J->SetStringField(TEXT("class"), CompClass(Data));
		if (Data->IsRootComponent()) J->SetBoolField(TEXT("root"), true);
		if (Data->IsInheritedComponent()) J->SetBoolField(TEXT("inherited"), true);
		const FString Parent = CompParent(Data);
		if (!Parent.IsEmpty()) J->SetStringField(TEXT("parent"), Parent);
		Rows.Add(MakeShared<FJsonValueObject>(J));
	}
	Obj->SetArrayField(TEXT("components"), Rows);
}
} // namespace

FPixieJson PixieCmd::Components(const FPixieJson& Req)
{
	FString Error;
	UBlueprint* Blueprint = LoadBlueprint(GetStr(Req, TEXT("blueprint")), Error);
	if (!Blueprint) return ErrorJson(Error);
	USubobjectDataSubsystem* Sds = GEngine ? GEngine->GetEngineSubsystem<USubobjectDataSubsystem>() : nullptr;
	if (!Sds) return ErrorJson(TEXT("SubobjectDataSubsystem is not available in this editor"));

	const FString Action = Normalize(GetStr(Req, TEXT("action"), TEXT("list")));
	TArray<FSubobjectDataHandle> Handles;
	Sds->K2_GatherSubobjectDataForBlueprint(Blueprint, Handles);

	if (Action == TEXT("list"))
	{
		FPixieJson Result = MakeOk();
		SetComponentsJson(Result, Handles);
		return Result;
	}

	const bool bAdd = Action == TEXT("add");
	const bool bRemove = Action == TEXT("remove") || Action == TEXT("delete");
	const bool bRename = Action == TEXT("rename");
	const bool bAttach = Action == TEXT("attach");
	if (!bAdd && !bRemove && !bRename && !bAttach)
	{
		return ErrorJson(FString::Printf(TEXT("unknown action '%s'"), *GetStr(Req, TEXT("action"))),
			{ TEXT("list"), TEXT("add"), TEXT("remove"), TEXT("rename"), TEXT("attach") });
	}

	const FString Name = GetStr(Req, TEXT("name"));
	const FString ParentName = GetStr(Req, TEXT("parent"));
	const FString NewName = GetStr(Req, TEXT("new_name"));

	// ---- validate first: a refused request must not touch the Blueprint ----
	UClass* ClassToAdd = nullptr;
	FSubobjectDataHandle ParentHandle = FSubobjectDataHandle::InvalidHandle;
	FString ExistingSameClass;
	if (bAdd)
	{
		const FString ClassName = GetStr(Req, TEXT("class"));
		ClassToAdd = ResolveClass(ClassName, UActorComponent::StaticClass());
		if (!ClassToAdd)
		{
			return ErrorJson(FString::Printf(TEXT("Component class not found: %s. Examples: StaticMeshComponent, SkeletalMeshComponent, BoxComponent, SphereComponent, CapsuleComponent, PointLightComponent, SpotLightComponent, AudioComponent, SpringArmComponent, CameraComponent, ArrowComponent, WidgetComponent, NiagaraComponent"), *ClassName));
		}
		if (!ParentName.IsEmpty())
		{
			ParentHandle = FindComponent(Handles, ParentName);
			if (!ParentHandle.IsValid())
			{
				return ErrorJson(FString::Printf(TEXT("Parent component not found: %s. Available: %s"), *ParentName,
					*FString::Join(CompNames(Handles), TEXT(", "))));
			}
		}
		else
		{
			for (const FSubobjectDataHandle& Handle : Handles)
			{
				const FSubobjectData* Data = Handle.GetData();
				if (Data && Data->IsRootComponent()) { ParentHandle = Handle; break; }
			}
			if (!ParentHandle.IsValid())
			{
				for (const FSubobjectDataHandle& Handle : Handles)
				{
					const FSubobjectData* Data = Handle.GetData();
					if (Data && !Data->IsActor()) { ParentHandle = Handle; break; }
				}
			}
			if (!ParentHandle.IsValid() && Handles.Num() > 0) ParentHandle = Handles[0];
		}
		if (!ParentHandle.IsValid()) return ErrorJson(TEXT("The Blueprint has no root object to add a component to"));
		for (const FSubobjectDataHandle& Handle : Handles)
		{
			const FSubobjectData* Data = Handle.GetData();
			if (Data && !Data->IsActor() && CompClass(Data).Equals(ClassToAdd->GetName(), ESearchCase::IgnoreCase))
			{
				ExistingSameClass = CompName(Data);
				break;
			}
		}
	}

	FSubobjectDataHandle TargetHandle = FSubobjectDataHandle::InvalidHandle;
	FString TargetName;
	if (bRemove || bRename || bAttach)
	{
		TargetHandle = FindComponent(Handles, Name);
		if (!TargetHandle.IsValid())
		{
			return ErrorJson(FString::Printf(TEXT("Component not found: %s. Available: %s"), *Name,
				*FString::Join(CompNames(Handles), TEXT(", "))));
		}
		const FSubobjectData* TargetData = TargetHandle.GetData();
		TargetName = CompName(TargetData);
		if (TargetData && TargetData->IsInheritedComponent())
		{
			return ErrorJson(FString::Printf(TEXT("Component %s is inherited from the parent class: it cannot be removed/renamed here"), *TargetName));
		}
		if (bRename && NewName.IsEmpty()) return ErrorJson(TEXT("new_name is required"));
	}
	FSubobjectDataHandle NewParentHandle = FSubobjectDataHandle::InvalidHandle;
	if (bAttach)
	{
		NewParentHandle = FindComponent(Handles, ParentName);
		if (!NewParentHandle.IsValid())
		{
			return ErrorJson(FString::Printf(TEXT("New parent not found: %s. Available: %s"), *ParentName,
				*FString::Join(CompNames(Handles), TEXT(", "))));
		}
	}

	// ---- apply as one undoable edit ----
	{
		FAtomicEdit Edit(UndoTitle(Req, LOCTEXT("PixieComponents", "Pixie: edit Blueprint components")));
		Blueprint->Modify();
		if (bAdd)
		{
			FAddNewSubobjectParams Params;
			Params.ParentHandle = ParentHandle;
			Params.NewClass = ClassToAdd;
			Params.BlueprintContext = Blueprint;
			FText FailReason;
			const FSubobjectDataHandle NewHandle = Sds->AddNewSubobject(Params, FailReason);
			if (!NewHandle.IsValid())
			{
				return Edit.Fail(ErrorJson(FString::Printf(TEXT("Could not add the component: %s"), *FailReason.ToString())));
			}
			if (!Name.IsEmpty())
			{
				Sds->RenameSubobject(NewHandle, FText::FromString(Name));
			}
		}
		else if (bRemove)
		{
			const FSubobjectDataHandle Context = Handles.Num() > 0 ? Handles[0] : FSubobjectDataHandle::InvalidHandle;
			Sds->DeleteSubobject(Context, TargetHandle, Blueprint);
		}
		else if (bRename)
		{
			if (!Sds->RenameSubobject(TargetHandle, FText::FromString(NewName)))
			{
				return Edit.Fail(ErrorJson(TEXT("UE refused the rename (name taken?)")));
			}
		}
		else if (bAttach)
		{
			if (!Sds->AttachSubobject(NewParentHandle, TargetHandle))
			{
				return Edit.Fail(ErrorJson(TEXT("UE refused to attach (the parent must be a SceneComponent)")));
			}
		}
		FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
		Edit.Commit();
	}

	// Refresh the subobject tree after the structural change and compile, like the Python path did.
	Handles.Reset();
	Sds->K2_GatherSubobjectDataForBlueprint(Blueprint, Handles);
	FKismetEditorUtilities::CompileBlueprint(Blueprint);

	FPixieJson Result = MakeOk();
	if (bAdd)
	{
		FString AddedName = Name;
		FString AddedClass = ClassToAdd->GetName();
		FString ParentLabel;
		if (const FSubobjectData* ParentData = ParentHandle.GetData())
		{
			ParentLabel = ParentData->IsActor() ? ParentData->GetDisplayName().ToString() : CompName(ParentData);
		}
		if (AddedName.IsEmpty())
		{
			for (const FSubobjectDataHandle& Handle : Handles)
			{
				const FSubobjectData* Data = Handle.GetData();
				if (Data && !Data->IsActor() && CompClass(Data).Equals(AddedClass, ESearchCase::IgnoreCase))
				{
					const FString Candidate = CompName(Data);
					if (ExistingSameClass.IsEmpty() || Candidate != ExistingSameClass) AddedName = Candidate;
				}
			}
		}
		if (!AddedName.IsEmpty())
		{
			const FSubobjectDataHandle AddedHandle = FindComponent(Handles, AddedName);
			if (AddedHandle.IsValid())
			{
				const FSubobjectData* AddedData = AddedHandle.GetData();
				AddedClass = CompClass(AddedData);
				const FString ParentAfter = CompParent(AddedData);
				if (!ParentAfter.IsEmpty()) ParentLabel = ParentAfter;
			}
		}
		Result->SetStringField(TEXT("added"), AddedName);
		Result->SetStringField(TEXT("class"), AddedClass);
		Result->SetStringField(TEXT("parent"), ParentLabel);
		if (AddedClass.Equals(TEXT("StaticMeshComponent"), ESearchCase::IgnoreCase))
		{
			Result->SetStringField(TEXT("hint"), FString::Printf(
				TEXT("A StaticMeshComponent without a StaticMesh is INVISIBLE: set its mesh with ue_set_blueprint_property(blueprint_path='/Game/.../BP_Name', component_name='%s', property_name='StaticMesh', value='/Engine/BasicShapes/Cube.Cube')"),
				*AddedName));
		}
		if (!ExistingSameClass.IsEmpty())
		{
			FPixieJson Existing = MakeShared<FJsonObject>();
			Existing->SetStringField(TEXT("name"), ExistingSameClass);
			Existing->SetStringField(TEXT("class"), AddedClass);
			Result->SetObjectField(TEXT("existing_same_class"), Existing);
			Result->SetStringField(TEXT("warning"), FString::Printf(
				TEXT("The Blueprint already has %s '%s': a second %s was added. If the logic or a template was meant for the existing component, use '%s' as component_name (or remove the duplicate with ue_bp_components action=remove)."),
				*AddedClass, *ExistingSameClass, *AddedClass, *ExistingSameClass));
		}
	}
	else if (bRemove)
	{
		Result->SetStringField(TEXT("removed"), TargetName);
	}
	else if (bRename)
	{
		Result->SetStringField(TEXT("renamed"), TargetName);
		Result->SetStringField(TEXT("to"), NewName);
	}
	else if (bAttach)
	{
		FString ParentLabel = ParentName;
		if (const FSubobjectData* ParentData = NewParentHandle.GetData()) ParentLabel = CompName(ParentData);
		Result->SetStringField(TEXT("attached"), TargetName);
		Result->SetStringField(TEXT("to"), ParentLabel);
	}
	SetStrings(Result, TEXT("components_now"), CompNames(Handles));
	return Result;
}
