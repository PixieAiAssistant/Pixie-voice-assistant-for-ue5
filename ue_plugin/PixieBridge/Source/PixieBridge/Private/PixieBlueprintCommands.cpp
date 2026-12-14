// Blueprint structure commands: describe, variables, functions (+ dispatchers, event graphs),
// interfaces, compile.

#include "PixieCommands.h"

#include "Components/ActorComponent.h"
#include "EdGraph/EdGraph.h"
#include "EdGraphSchema_K2.h"
#include "Engine/Blueprint.h"
#include "Engine/SCS_Node.h"
#include "Engine/SimpleConstructionScript.h"
#include "GameFramework/Actor.h"
#include "K2Node_CallFunction.h"
#include "K2Node_Event.h"
#include "K2Node_FunctionEntry.h"
#include "K2Node_FunctionResult.h"
#include "Kismet2/BlueprintEditorUtils.h"
#include "Kismet2/CompilerResultsLog.h"
#include "Kismet2/KismetEditorUtilities.h"
#include "Logging/TokenizedMessage.h"
#include "ScopedTransaction.h"

#define LOCTEXT_NAMESPACE "PixieBridge"

using namespace Pixie;

namespace
{
const UEdGraphSchema_K2* K2()
{
	return GetDefault<UEdGraphSchema_K2>();
}

FString StatusName(const UBlueprint* Blueprint)
{
	switch (Blueprint->Status)
	{
	case BS_UpToDate:             return TEXT("ok");
	case BS_UpToDateWithWarnings: return TEXT("warnings");
	case BS_Error:                return TEXT("error");
	case BS_Dirty:                return TEXT("dirty (needs compile)");
	default:                      return TEXT("unknown");
	}
}

FString BlueprintTypeName(const UBlueprint* Blueprint)
{
	switch (Blueprint->BlueprintType)
	{
	case BPTYPE_Const:           return TEXT("const");
	case BPTYPE_MacroLibrary:    return TEXT("macro_library");
	case BPTYPE_Interface:       return TEXT("interface");
	case BPTYPE_LevelScript:     return TEXT("level_script");
	case BPTYPE_FunctionLibrary: return TEXT("function_library");
	default:                     return TEXT("normal");
	}
}

UK2Node_FunctionEntry* FindEntry(UEdGraph* Graph)
{
	TArray<UK2Node_FunctionEntry*> Nodes;
	if (Graph) Graph->GetNodesOfClass(Nodes);
	return Nodes.Num() > 0 ? Nodes[0] : nullptr;
}

UK2Node_FunctionResult* FindResult(UEdGraph* Graph)
{
	TArray<UK2Node_FunctionResult*> Nodes;
	if (Graph) Graph->GetNodesOfClass(Nodes);
	return Nodes.Num() > 0 ? Nodes[0] : nullptr;
}

UK2Node_FunctionResult* FindOrCreateResult(UEdGraph* Graph, UK2Node_FunctionEntry* Entry)
{
	if (UK2Node_FunctionResult* Existing = FindResult(Graph))
	{
		return Existing;
	}
	UK2Node_FunctionResult* Result = SpawnNode<UK2Node_FunctionResult>(Graph, [Entry](UK2Node_FunctionResult* Node)
	{
		Node->FunctionReference = Entry->FunctionReference;
		Node->NodePosX = Entry->NodePosX + 450;
		Node->NodePosY = Entry->NodePosY;
	});

	UEdGraphPin* Then = Entry->FindPin(UEdGraphSchema_K2::PN_Then);
	UEdGraphPin* Exec = Result->FindPin(UEdGraphSchema_K2::PN_Execute);
	if (Then && Exec && Then->LinkedTo.Num() == 0)
	{
		K2()->TryCreateConnection(Then, Exec);
	}
	return Result;
}

TArray<TSharedPtr<FJsonValue>> UserPinsJson(const UK2Node_EditablePinBase* Node)
{
	TArray<TSharedPtr<FJsonValue>> Out;
	if (!Node) return Out;
	for (const TSharedPtr<FUserPinInfo>& Pin : Node->UserDefinedPins)
	{
		if (!Pin.IsValid()) continue;
		FPixieJson J = MakeShared<FJsonObject>();
		J->SetStringField(TEXT("name"), Pin->PinName.ToString());
		J->SetStringField(TEXT("type"), PinTypeToString(Pin->PinType));
		Out.Add(MakeShared<FJsonValueObject>(J));
	}
	return Out;
}

FPixieJson FunctionJson(UBlueprint* Blueprint, UEdGraph* Graph)
{
	FPixieJson J = MakeShared<FJsonObject>();
	J->SetStringField(TEXT("name"), Graph->GetName());
	UK2Node_FunctionEntry* Entry = FindEntry(Graph);
	J->SetArrayField(TEXT("inputs"), UserPinsJson(Entry));
	J->SetArrayField(TEXT("outputs"), UserPinsJson(FindResult(Graph)));
	if (Entry && (Entry->GetExtraFlags() & FUNC_BlueprintPure))
	{
		J->SetBoolField(TEXT("pure"), true);
	}
	if (Blueprint->ParentClass && Blueprint->ParentClass->FindFunctionByName(Graph->GetFName()))
	{
		J->SetBoolField(TEXT("override"), true);
	}
	J->SetNumberField(TEXT("nodes"), Graph->Nodes.Num());
	return J;
}

FString CdoValue(UBlueprint* Blueprint, const FName& VarName)
{
	UClass* Class = Blueprint->GeneratedClass;
	UObject* Cdo = Class ? Class->GetDefaultObject(false) : nullptr;
	FProperty* Prop = Cdo ? FindFProperty<FProperty>(Class, VarName) : nullptr;
	if (!Prop)
	{
		return FString();
	}
	FString Out;
	Prop->ExportText_InContainer(0, Out, Cdo, nullptr, Cdo, PPF_None);
	return Out.Len() > 160 ? Out.Left(160) + TEXT("...") : Out;
}

FPixieJson VariableJson(UBlueprint* Blueprint, const FBPVariableDescription& Var)
{
	FPixieJson J = MakeShared<FJsonObject>();
	J->SetStringField(TEXT("name"), Var.VarName.ToString());
	J->SetStringField(TEXT("type"), PinTypeToString(Var.VarType));
	const FString Value = CdoValue(Blueprint, Var.VarName);
	if (!Value.IsEmpty()) J->SetStringField(TEXT("value"), Value);
	if (!Var.Category.IsEmpty() && !Var.Category.EqualTo(UEdGraphSchema_K2::VR_DefaultCategory))
	{
		J->SetStringField(TEXT("category"), Var.Category.ToString());
	}
	if (!(Var.PropertyFlags & CPF_DisableEditOnInstance)) J->SetBoolField(TEXT("instance_editable"), true);
	if (Var.PropertyFlags & CPF_BlueprintReadOnly)         J->SetBoolField(TEXT("read_only"), true);
	if (Var.PropertyFlags & CPF_Net)                       J->SetBoolField(TEXT("replicated"), true);
	if (Var.HasMetaData(FBlueprintMetadata::MD_ExposeOnSpawn)) J->SetBoolField(TEXT("expose_on_spawn"), true);
	return J;
}

TArray<FString> VariableNames(UBlueprint* Blueprint)
{
	TArray<FString> Names;
	for (const FBPVariableDescription& Var : Blueprint->NewVariables)
	{
		Names.Add(Var.VarName.ToString());
	}
	return Names;
}

bool ParseParamList(const FPixieJson& Req, const FString& Key, TArray<TPair<FName, FEdGraphPinType>>& Out, FString& OutError)
{
	const TArray<TSharedPtr<FJsonValue>>* Items = nullptr;
	if (!Req->TryGetArrayField(Key, Items)) return true;
	for (const TSharedPtr<FJsonValue>& Item : *Items)
	{
		const FPixieJson P = Item->AsObject();
		const FString Name = GetStr(P, TEXT("name"));
		FEdGraphPinType Type;
		if (Name.IsEmpty())
		{
			OutError = FString::Printf(TEXT("every entry of '%s' needs 'name' and 'type'"), *Key);
			return false;
		}
		if (!ParsePinType(GetStr(P, TEXT("type")), Type, OutError)) return false;
		Out.Add(TPair<FName, FEdGraphPinType>(FName(*Name), Type));
	}
	return true;
}

void RefreshCallers(UBlueprint* Blueprint, const FName& FunctionName)
{
	for (UEdGraph* Graph : GetAllGraphs(Blueprint))
	{
		TArray<UK2Node_CallFunction*> Calls;
		Graph->GetNodesOfClass(Calls);
		for (UK2Node_CallFunction* Call : Calls)
		{
			if (Call->FunctionReference.GetMemberName() == FunctionName)
			{
				Call->ReconstructNode();
			}
		}
	}
}

bool IsNameFree(UBlueprint* Blueprint, const FString& Name)
{
	return FBlueprintEditorUtils::FindUniqueKismetName(Blueprint, Name) == FName(*Name);
}

bool SetCdoDefault(UBlueprint* Blueprint, const FName& VarName, const TSharedPtr<FJsonValue>& Value, FString& OutError)
{
	const int32 Index = FBlueprintEditorUtils::FindNewVariableIndex(Blueprint, VarName);
	if (Index == INDEX_NONE)
	{
		OutError = FString::Printf(TEXT("variable '%s' not found"), *VarName.ToString());
		return false;
	}
	const FEdGraphPinType& Type = Blueprint->NewVariables[Index].VarType;
	FString Text = JsonToPropertyText(Value, Type);
	const bool bStringLike = !Type.IsContainer() &&
		(Type.PinCategory == UEdGraphSchema_K2::PC_String || Type.PinCategory == UEdGraphSchema_K2::PC_Name ||
		 Type.PinCategory == UEdGraphSchema_K2::PC_Text);
	if (bStringLike && !Text.StartsWith(TEXT("\"")))
	{
		Text = FString::Printf(TEXT("\"%s\""), *Text.ReplaceCharWithEscapedChar());
	}

	// The property exists on the generated class only after a compile.
	FKismetEditorUtilities::CompileBlueprint(Blueprint);
	UClass* Class = Blueprint->GeneratedClass;
	UObject* Cdo = Class ? Class->GetDefaultObject() : nullptr;
	FProperty* Prop = Cdo ? FindFProperty<FProperty>(Class, VarName) : nullptr;
	if (!Prop)
	{
		OutError = TEXT("variable is not on the compiled class yet (fix compile errors first)");
		return false;
	}
	Cdo->Modify();
#if PIXIE_UE_AT_LEAST(5, 1)
	const TCHAR* End = Prop->ImportText_InContainer(*Text, Cdo, Cdo, PPF_None);
#else
	const TCHAR* End = Prop->ImportText(*Text, Prop->ContainerPtrToValuePtr<uint8>(Cdo), PPF_None, Cdo);
#endif
	if (!End)
	{
		OutError = FString::Printf(TEXT("value %s is not valid for %s (%s)"), *Text, *VarName.ToString(), *PinTypeToString(Type));
		return false;
	}
	Cdo->MarkPackageDirty();
	return true;
}

void ApplyVariableFlags(UBlueprint* Blueprint, const FName& VarName, const FPixieJson& Req)
{
	if (HasBool(Req, TEXT("instance_editable")))
	{
		FBlueprintEditorUtils::SetBlueprintOnlyEditableFlag(Blueprint, VarName, !GetBool(Req, TEXT("instance_editable")));
	}
	if (HasBool(Req, TEXT("read_only")))
	{
		FBlueprintEditorUtils::SetBlueprintPropertyReadOnlyFlag(Blueprint, VarName, GetBool(Req, TEXT("read_only")));
	}
	if (HasBool(Req, TEXT("expose_on_spawn")))
	{
		if (GetBool(Req, TEXT("expose_on_spawn")))
		{
			FBlueprintEditorUtils::SetBlueprintOnlyEditableFlag(Blueprint, VarName, false);
			FBlueprintEditorUtils::SetBlueprintVariableMetaData(Blueprint, VarName, nullptr, FBlueprintMetadata::MD_ExposeOnSpawn, TEXT("true"));
		}
		else
		{
			FBlueprintEditorUtils::RemoveBlueprintVariableMetaData(Blueprint, VarName, nullptr, FBlueprintMetadata::MD_ExposeOnSpawn);
		}
	}
	if (!GetStr(Req, TEXT("category")).IsEmpty())
	{
		FBlueprintEditorUtils::SetBlueprintVariableCategory(Blueprint, VarName, nullptr, FText::FromString(GetStr(Req, TEXT("category"))));
	}
	if (!GetStr(Req, TEXT("tooltip")).IsEmpty())
	{
		FBlueprintEditorUtils::SetBlueprintVariableMetaData(Blueprint, VarName, nullptr, FBlueprintMetadata::MD_Tooltip, GetStr(Req, TEXT("tooltip")));
	}
	if (HasBool(Req, TEXT("replicated")))
	{
		const int32 Index = FBlueprintEditorUtils::FindNewVariableIndex(Blueprint, VarName);
		if (Index != INDEX_NONE)
		{
			FBPVariableDescription& Var = Blueprint->NewVariables[Index];
			if (GetBool(Req, TEXT("replicated"))) Var.PropertyFlags |= CPF_Net;
			else Var.PropertyFlags &= ~CPF_Net;
		}
	}
}

UFunction* FindOverridable(UBlueprint* Blueprint, const FString& Name, TArray<FString>& OutHints)
{
	TArray<UClass*> Sources;
	if (Blueprint->ParentClass) Sources.Add(Blueprint->ParentClass);
	for (const FBPInterfaceDescription& Interface : Blueprint->ImplementedInterfaces)
	{
		if (Interface.Interface) Sources.Add(Interface.Interface.Get());
	}
	const FString N = Normalize(Name);
	TArray<FString> All;
	for (UClass* Source : Sources)
	{
		for (TFieldIterator<UFunction> It(Source, EFieldIteratorFlags::IncludeSuper); It; ++It)
		{
			if (!It->HasAnyFunctionFlags(FUNC_BlueprintEvent) || It->HasAnyFunctionFlags(FUNC_Delegate)) continue;
			if (Normalize(It->GetName()) == N || Normalize(It->GetMetaData(TEXT("DisplayName"))) == N) return *It;
			All.AddUnique(It->GetName());
		}
	}
	OutHints = Suggest(Name, All);
	return nullptr;
}

} // namespace

// =====================================================================================

FPixieJson PixieCmd::CompileAndCollect(UBlueprint* Blueprint)
{
	FCompilerResultsLog Log;
	FKismetEditorUtilities::CompileBlueprint(Blueprint, EBlueprintCompileOptions::None, &Log);
	TArray<FString> Errors, Warnings;
	for (const TSharedRef<FTokenizedMessage>& Message : Log.Messages)
	{
		const FString Text = Message->ToText().ToString();
		const EMessageSeverity::Type Severity = Message->GetSeverity();
		if (Severity == EMessageSeverity::Error && Errors.Num() < 15)
		{
			Errors.Add(Text);
		}
		else if ((Severity == EMessageSeverity::Warning || Severity == EMessageSeverity::PerformanceWarning) && Warnings.Num() < 10)
		{
			Warnings.Add(Text);
		}
	}
	FPixieJson Result = MakeShared<FJsonObject>();
	Result->SetStringField(TEXT("status"), StatusName(Blueprint));
	SetStrings(Result, TEXT("errors"), Errors);
	SetStrings(Result, TEXT("warnings"), Warnings);
	return Result;
}

FPixieJson PixieCmd::Compile(const FPixieJson& Req)
{
	FString Error;
	UBlueprint* Blueprint = LoadBlueprint(GetStr(Req, TEXT("blueprint")), Error);
	if (!Blueprint) return ErrorJson(Error);
	FPixieJson Compiled = CompileAndCollect(Blueprint);
	FPixieJson Result = MakeOk();
	Result->SetStringField(TEXT("blueprint"), Blueprint->GetPathName());
	Result->SetObjectField(TEXT("compile"), Compiled);
	return Result;
}

FPixieJson PixieCmd::Describe(const FPixieJson& Req)
{
	FString Error;
	UBlueprint* Blueprint = LoadBlueprint(GetStr(Req, TEXT("blueprint")), Error);
	if (!Blueprint) return ErrorJson(Error);

	FPixieJson Result = MakeOk();
	Result->SetStringField(TEXT("blueprint"), Blueprint->GetPathName());
	Result->SetStringField(TEXT("parent"), Blueprint->ParentClass ? Blueprint->ParentClass->GetName() : TEXT("None"));
	Result->SetStringField(TEXT("type"), BlueprintTypeName(Blueprint));
	Result->SetStringField(TEXT("status"), StatusName(Blueprint));

	// Components: inherited native ones + the Blueprint's own construction-script tree.
	TArray<TSharedPtr<FJsonValue>> Components;
	if (Blueprint->GeneratedClass)
	{
		if (AActor* Cdo = Cast<AActor>(Blueprint->GeneratedClass->GetDefaultObject(false)))
		{
			TInlineComponentArray<UActorComponent*> Native;
			Cdo->GetComponents(Native);
			for (UActorComponent* Component : Native)
			{
				if (!Component || Component->CreationMethod != EComponentCreationMethod::Native) continue;
				FPixieJson J = MakeShared<FJsonObject>();
				J->SetStringField(TEXT("name"), Component->GetName());
				J->SetStringField(TEXT("class"), Component->GetClass()->GetName());
				J->SetBoolField(TEXT("inherited"), true);
				Components.Add(MakeShared<FJsonValueObject>(J));
			}
		}
	}
	if (USimpleConstructionScript* Scs = Blueprint->SimpleConstructionScript)
	{
		TMap<USCS_Node*, USCS_Node*> Parents;
		for (USCS_Node* Node : Scs->GetAllNodes())
		{
			if (!Node) continue;
			for (USCS_Node* Child : Node->GetChildNodes())
			{
				if (Child) Parents.Add(Child, Node);
			}
		}
		for (USCS_Node* Node : Scs->GetAllNodes())
		{
			if (!Node) continue;
			FPixieJson J = MakeShared<FJsonObject>();
			J->SetStringField(TEXT("name"), Node->GetVariableName().ToString());
			J->SetStringField(TEXT("class"), Node->ComponentClass ? Node->ComponentClass->GetName() : TEXT("?"));
			if (USCS_Node* const* Parent = Parents.Find(Node))
			{
				J->SetStringField(TEXT("parent"), (*Parent)->GetVariableName().ToString());
			}
			else if (Node->ParentComponentOrVariableName != NAME_None)
			{
				J->SetStringField(TEXT("parent"), Node->ParentComponentOrVariableName.ToString());
			}
			if (Scs->GetRootNodes().Contains(Node) && !Parents.Contains(Node) && Node->ParentComponentOrVariableName == NAME_None)
			{
				J->SetBoolField(TEXT("root"), true);
			}
			Components.Add(MakeShared<FJsonValueObject>(J));
		}
	}
	Result->SetArrayField(TEXT("components"), Components);

	TArray<TSharedPtr<FJsonValue>> Variables, Dispatchers;
	for (const FBPVariableDescription& Var : Blueprint->NewVariables)
	{
		if (Var.VarType.PinCategory == UEdGraphSchema_K2::PC_MCDelegate)
		{
			FPixieJson J = MakeShared<FJsonObject>();
			J->SetStringField(TEXT("name"), Var.VarName.ToString());
			UEdGraph* Signature = FindGraph(Blueprint, Var.VarName.ToString());
			J->SetArrayField(TEXT("params"), UserPinsJson(FindEntry(Signature)));
			Dispatchers.Add(MakeShared<FJsonValueObject>(J));
		}
		else
		{
			Variables.Add(MakeShared<FJsonValueObject>(VariableJson(Blueprint, Var)));
		}
	}
	Result->SetArrayField(TEXT("variables"), Variables);
	Result->SetArrayField(TEXT("dispatchers"), Dispatchers);

	TArray<TSharedPtr<FJsonValue>> Functions;
	for (UEdGraph* Graph : Blueprint->FunctionGraphs)
	{
		if (Graph) Functions.Add(MakeShared<FJsonValueObject>(FunctionJson(Blueprint, Graph)));
	}
	Result->SetArrayField(TEXT("functions"), Functions);

	TArray<FString> Macros;
	for (UEdGraph* Graph : Blueprint->MacroGraphs)
	{
		if (Graph) Macros.Add(Graph->GetName());
	}
	SetStrings(Result, TEXT("macros"), Macros);

	TArray<TSharedPtr<FJsonValue>> EventGraphs;
	for (UEdGraph* Graph : Blueprint->UbergraphPages)
	{
		if (!Graph) continue;
		FPixieJson J = MakeShared<FJsonObject>();
		J->SetStringField(TEXT("name"), Graph->GetName());
		J->SetNumberField(TEXT("nodes"), Graph->Nodes.Num());
		TArray<UK2Node_Event*> Events;
		Graph->GetNodesOfClass(Events);
		TArray<FString> EventList;
		for (UK2Node_Event* Event : Events)
		{
			EventList.Add(FString::Printf(TEXT("%s [%s]%s"), *NodeTitle(Event), *NodeId(Event), Event->IsNodeEnabled() ? TEXT("") : TEXT(" (disabled)")));
		}
		SetStrings(J, TEXT("events"), EventList);
		EventGraphs.Add(MakeShared<FJsonValueObject>(J));
	}
	Result->SetArrayField(TEXT("event_graphs"), EventGraphs);

	TArray<FString> Interfaces;
	for (const FBPInterfaceDescription& Interface : Blueprint->ImplementedInterfaces)
	{
		if (Interface.Interface) Interfaces.Add(Interface.Interface->GetName());
	}
	SetStrings(Result, TEXT("interfaces"), Interfaces);
	return Result;
}

FPixieJson PixieCmd::Variables(const FPixieJson& Req)
{
	FString Error;
	UBlueprint* Blueprint = LoadBlueprint(GetStr(Req, TEXT("blueprint")), Error);
	if (!Blueprint) return ErrorJson(Error);

	const FString Action = Normalize(GetStr(Req, TEXT("action"), TEXT("list")));
	if (Action == TEXT("list"))
	{
		TArray<TSharedPtr<FJsonValue>> Out;
		for (const FBPVariableDescription& Var : Blueprint->NewVariables)
		{
			if (Var.VarType.PinCategory != UEdGraphSchema_K2::PC_MCDelegate)
			{
				Out.Add(MakeShared<FJsonValueObject>(VariableJson(Blueprint, Var)));
			}
		}
		FPixieJson Result = MakeOk();
		Result->SetArrayField(TEXT("variables"), Out);
		return Result;
	}

	const FString Name = GetStr(Req, TEXT("name"));
	if (Name.IsEmpty()) return ErrorJson(TEXT("'name' is required"));
	const FName VarName(*Name);
	const int32 Index = FBlueprintEditorUtils::FindNewVariableIndex(Blueprint, VarName);
	const bool bHasDefault = Req->HasField(TEXT("default"));
	FName FinalName = VarName;

	// ---- validate everything first: a refused request must not touch the Blueprint ----
	const bool bAdd = Action == TEXT("add");
	const bool bRemove = Action == TEXT("remove") || Action == TEXT("delete");
	const bool bRename = Action == TEXT("rename");
	const bool bSetType = Action == TEXT("settype");
	const bool bUpdate = Action == TEXT("update") || Action == TEXT("setflags") || Action == TEXT("setdefault");
	if (!bAdd && !bRemove && !bRename && !bSetType && !bUpdate)
	{
		return ErrorJson(FString::Printf(TEXT("unknown action '%s'"), *GetStr(Req, TEXT("action"))),
			{ TEXT("list"), TEXT("add"), TEXT("remove"), TEXT("rename"), TEXT("set_type"), TEXT("update"), TEXT("set_default") });
	}
	FEdGraphPinType Type;
	if (bAdd)
	{
		if (Index != INDEX_NONE) return ErrorJson(FString::Printf(TEXT("variable '%s' already exists"), *Name));
		if (!IsNameFree(Blueprint, Name)) return ErrorJson(FString::Printf(TEXT("name '%s' is already used by another member (function, component or inherited variable)"), *Name));
		if (!ParsePinType(GetStr(Req, TEXT("type")), Type, Error)) return ErrorJson(Error);
	}
	else
	{
		if (Index == INDEX_NONE)
		{
			TArray<FString> Hints = Suggest(Name, VariableNames(Blueprint));
			return ErrorJson(FString::Printf(TEXT("variable '%s' not found (only variables declared in this Blueprint can be edited)"), *Name),
				Hints.Num() > 0 ? Hints : VariableNames(Blueprint));
		}
		Type = Blueprint->NewVariables[Index].VarType;
		if (bSetType && !ParsePinType(GetStr(Req, TEXT("type")), Type, Error)) return ErrorJson(Error);
	}
	FString NewName;
	if (bRename)
	{
		NewName = GetStr(Req, TEXT("new_name"));
		if (NewName.IsEmpty() || !IsNameFree(Blueprint, NewName)) return ErrorJson(FString::Printf(TEXT("new_name '%s' is empty or already used"), *NewName));
	}
	if (bHasDefault && !bRemove && !ValidateScalarText(Type, JsonToPropertyText(Req->TryGetField(TEXT("default")), Type), Error))
	{
		return ErrorJson(FString::Printf(TEXT("default value failed: %s. %s"), *Error,
			bAdd ? TEXT("The variable was NOT added; retry with a valid value") : TEXT("Nothing was changed")));
	}

	// ---- apply ----
	{
		FAtomicEdit Edit(UndoTitle(Req, LOCTEXT("PixieVariables", "Pixie: edit Blueprint variable")));
		Blueprint->Modify();
		if (bAdd)
		{
			if (!FBlueprintEditorUtils::AddMemberVariable(Blueprint, VarName, Type))
			{
				return Edit.Fail(ErrorJson(FString::Printf(TEXT("could not add variable '%s'"), *Name)));
			}
			ApplyVariableFlags(Blueprint, VarName, Req);
		}
		else if (bRemove)
		{
			FBlueprintEditorUtils::RemoveMemberVariable(Blueprint, VarName);
		}
		else if (bRename)
		{
			FBlueprintEditorUtils::RenameMemberVariable(Blueprint, VarName, FName(*NewName));
			FinalName = FName(*NewName);
		}
		else if (bSetType)
		{
			FBlueprintEditorUtils::ChangeMemberVariableType(Blueprint, VarName, Type);
			ApplyVariableFlags(Blueprint, VarName, Req);
		}
		else
		{
			ApplyVariableFlags(Blueprint, VarName, Req);
		}
		FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
		Edit.Commit();
	}

	FPixieJson Result = MakeOk();
	if (bHasDefault && Action != TEXT("remove") && Action != TEXT("delete"))
	{
		if (!SetCdoDefault(Blueprint, FinalName, Req->TryGetField(TEXT("default")), Error))
		{
			if (Action == TEXT("add"))
			{
				// Never leave a half-made variable behind: the model retries with a fixed value.
				FBlueprintEditorUtils::RemoveMemberVariable(Blueprint, FinalName);
				FKismetEditorUtilities::CompileBlueprint(Blueprint);
				return ErrorJson(FString::Printf(TEXT("default value failed: %s. The variable was NOT added; retry with a valid value"), *Error));
			}
			Result = ErrorJson(FString::Printf(TEXT("default value failed: %s. Other changes were applied, the old default is kept"), *Error));
		}
	}
	const int32 FinalIndex = FBlueprintEditorUtils::FindNewVariableIndex(Blueprint, FinalName);
	if (FinalIndex != INDEX_NONE)
	{
		Result->SetObjectField(TEXT("variable"), VariableJson(Blueprint, Blueprint->NewVariables[FinalIndex]));
	}
	return Result;
}

FPixieJson PixieCmd::Functions(const FPixieJson& Req)
{
	FString Error;
	UBlueprint* Blueprint = LoadBlueprint(GetStr(Req, TEXT("blueprint")), Error);
	if (!Blueprint) return ErrorJson(Error);

	const FString Action = Normalize(GetStr(Req, TEXT("action"), TEXT("list")));
	if (Action == TEXT("list"))
	{
		TArray<TSharedPtr<FJsonValue>> Out;
		for (UEdGraph* Graph : Blueprint->FunctionGraphs)
		{
			if (Graph) Out.Add(MakeShared<FJsonValueObject>(FunctionJson(Blueprint, Graph)));
		}
		FPixieJson Result = MakeOk();
		Result->SetArrayField(TEXT("functions"), Out);
		return Result;
	}

	const FString Name = GetStr(Req, TEXT("name"));
	if (Name.IsEmpty()) return ErrorJson(TEXT("'name' is required"));
	TArray<TPair<FName, FEdGraphPinType>> Inputs, Outputs;
	if (!ParseParamList(Req, TEXT("inputs"), Inputs, Error) || !ParseParamList(Req, TEXT("outputs"), Outputs, Error) ||
		!ParseParamList(Req, TEXT("params"), Inputs, Error))
	{
		return ErrorJson(Error);
	}

	FPixieJson Result = MakeOk();
	FAtomicEdit Edit(UndoTitle(Req, LOCTEXT("PixieFunctions", "Pixie: edit Blueprint function")));
	Blueprint->Modify();

	UEdGraph* Graph = nullptr;
	if (Action == TEXT("add") || Action == TEXT("override"))
	{
		if (UEdGraph* Existing = FindGraph(Blueprint, Name))
		{
			if (Action == TEXT("override") && Blueprint->FunctionGraphs.Contains(Existing))
			{
				Result->SetBoolField(TEXT("existing"), true);
				Graph = Existing;
			}
			else
			{
				return Edit.Fail(ErrorJson(FString::Printf(TEXT("a graph named '%s' already exists"), *Name)));
			}
		}
		else if (Action == TEXT("add"))
		{
			if (!IsNameFree(Blueprint, Name)) return Edit.Fail(ErrorJson(FString::Printf(TEXT("name '%s' is already used by another member"), *Name)));
			Graph = FBlueprintEditorUtils::CreateNewGraph(Blueprint, FName(*Name), UEdGraph::StaticClass(), UEdGraphSchema_K2::StaticClass());
			FBlueprintEditorUtils::AddFunctionGraph<UClass>(Blueprint, Graph, true, nullptr);
		}
		else
		{
			TArray<FString> Hints;
			UFunction* Function = FindOverridable(Blueprint, Name, Hints);
			if (!Function) return Edit.Fail(ErrorJson(FString::Printf(TEXT("'%s' is not an overridable function of the parent class or interfaces"), *Name), Hints));
			Graph = FBlueprintEditorUtils::CreateNewGraph(Blueprint, Function->GetFName(), UEdGraph::StaticClass(), UEdGraphSchema_K2::StaticClass());
			FBlueprintEditorUtils::AddFunctionGraph<UClass>(Blueprint, Graph, false, Function->GetOwnerClass());
		}
	}
	else if (Action == TEXT("adddispatcher"))
	{
		if (!IsNameFree(Blueprint, Name)) return Edit.Fail(ErrorJson(FString::Printf(TEXT("name '%s' is already used"), *Name)));
		FEdGraphPinType DelegateType;
		DelegateType.PinCategory = UEdGraphSchema_K2::PC_MCDelegate;
		if (!FBlueprintEditorUtils::AddMemberVariable(Blueprint, FName(*Name), DelegateType))
		{
			return Edit.Fail(ErrorJson(FString::Printf(TEXT("could not add dispatcher '%s'"), *Name)));
		}
		Graph = FBlueprintEditorUtils::CreateNewGraph(Blueprint, FName(*Name), UEdGraph::StaticClass(), UEdGraphSchema_K2::StaticClass());
		Graph->bEditable = false;
		K2()->CreateDefaultNodesForGraph(*Graph);
		K2()->CreateFunctionGraphTerminators(*Graph, static_cast<UClass*>(nullptr));
		K2()->AddExtraFunctionFlags(Graph, FUNC_BlueprintCallable | FUNC_BlueprintEvent | FUNC_Public);
		K2()->MarkFunctionEntryAsEditable(Graph, true);
		Blueprint->DelegateSignatureGraphs.Add(Graph);
		if (UK2Node_FunctionEntry* Entry = FindEntry(Graph))
		{
			for (const TPair<FName, FEdGraphPinType>& Param : Inputs)
			{
				Entry->CreateUserDefinedPin(Param.Key, Param.Value, EGPD_Output);
			}
		}
		Inputs.Empty();
	}
	else if (Action == TEXT("addeventgraph"))
	{
		if (FindGraph(Blueprint, Name)) return Edit.Fail(ErrorJson(FString::Printf(TEXT("a graph named '%s' already exists"), *Name)));
		Graph = FBlueprintEditorUtils::CreateNewGraph(Blueprint, FName(*Name), UEdGraph::StaticClass(), UEdGraphSchema_K2::StaticClass());
		FBlueprintEditorUtils::AddUbergraphPage(Blueprint, Graph);
	}
	else
	{
		Graph = FindGraph(Blueprint, Name);
		if (!Graph) return Edit.Fail(ErrorJson(FString::Printf(TEXT("function/graph '%s' not found"), *Name), GraphNames(Blueprint)));
		const bool bDispatcher = Blueprint->DelegateSignatureGraphs.Contains(Graph);

		if (Action == TEXT("remove") || Action == TEXT("delete") || Action == TEXT("removedispatcher"))
		{
			if (bDispatcher)
			{
				FBlueprintEditorUtils::RemoveMemberVariable(Blueprint, Graph->GetFName());
			}
			FBlueprintEditorUtils::RemoveGraph(Blueprint, Graph, EGraphRemoveFlags::Recompile);
			FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
			Result->SetStringField(TEXT("removed"), Name);
			return Result;
		}
		if (Action == TEXT("rename"))
		{
			const FString NewName = GetStr(Req, TEXT("new_name"));
			if (NewName.IsEmpty() || !IsNameFree(Blueprint, NewName)) return Edit.Fail(ErrorJson(FString::Printf(TEXT("new_name '%s' is empty or already used"), *NewName)));
			FBlueprintEditorUtils::RenameGraph(Graph, NewName);
		}
		else if (Action == TEXT("removeparam"))
		{
			const FName Param(*GetStr(Req, TEXT("param")));
			UK2Node_FunctionEntry* Entry = FindEntry(Graph);
			UK2Node_FunctionResult* ResultNode = FindResult(Graph);
			if (Entry) Entry->RemoveUserDefinedPinByName(Param);
			if (ResultNode) ResultNode->RemoveUserDefinedPinByName(Param);
		}
		else if (Action != TEXT("addparam") && Action != TEXT("update") && Action != TEXT("setflags"))
		{
			return Edit.Fail(ErrorJson(FString::Printf(TEXT("unknown action '%s'"), *GetStr(Req, TEXT("action"))),
				{ TEXT("list"), TEXT("add"), TEXT("override"), TEXT("remove"), TEXT("rename"), TEXT("add_param"), TEXT("remove_param"),
				  TEXT("update"), TEXT("add_dispatcher"), TEXT("remove_dispatcher"), TEXT("add_event_graph") }));
		}
	}

	// Parameters and flags shared by add / override / add_param / update.
	if (UK2Node_FunctionEntry* Entry = FindEntry(Graph))
	{
		if (Action == TEXT("addparam"))
		{
			FEdGraphPinType Type;
			const FString ParamName = GetStr(Req, TEXT("param"));
			if (ParamName.IsEmpty() || !ParsePinType(GetStr(Req, TEXT("type")), Type, Error))
			{
				return Edit.Fail(ErrorJson(ParamName.IsEmpty() ? FString(TEXT("'param' (name) is required")) : Error));
			}
			const bool bOutput = Normalize(GetStr(Req, TEXT("direction"), TEXT("input"))) == TEXT("output");
			(bOutput ? Outputs : Inputs).Add(TPair<FName, FEdGraphPinType>(FName(*ParamName), Type));
		}
		for (const TPair<FName, FEdGraphPinType>& Param : Inputs)
		{
			Entry->CreateUserDefinedPin(Param.Key, Param.Value, EGPD_Output);
		}
		if (Outputs.Num() > 0)
		{
			UK2Node_FunctionResult* ResultNode = FindOrCreateResult(Graph, Entry);
			for (const TPair<FName, FEdGraphPinType>& Param : Outputs)
			{
				ResultNode->CreateUserDefinedPin(Param.Key, Param.Value, EGPD_Input);
			}
		}
		if (HasBool(Req, TEXT("pure")))
		{
			const int32 Flags = Entry->GetExtraFlags();
			Entry->SetExtraFlags(GetBool(Req, TEXT("pure")) ? (Flags | FUNC_BlueprintPure) : (Flags & ~FUNC_BlueprintPure));
		}
		if (!GetStr(Req, TEXT("description")).IsEmpty())
		{
			Entry->MetaData.ToolTip = FText::FromString(GetStr(Req, TEXT("description")));
		}
		if (!GetStr(Req, TEXT("category")).IsEmpty())
		{
			FBlueprintEditorUtils::SetBlueprintFunctionOrMacroCategory(Graph, FText::FromString(GetStr(Req, TEXT("category"))), true);
		}
	}

	FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	RefreshCallers(Blueprint, Graph->GetFName());

	Result->SetStringField(TEXT("graph"), Graph->GetName());
	Result->SetStringField(TEXT("graph_kind"), GraphKind(Blueprint, Graph));
	if (Blueprint->FunctionGraphs.Contains(Graph))
	{
		Result->SetObjectField(TEXT("function"), FunctionJson(Blueprint, Graph));
	}
	TArray<TSharedPtr<FJsonValue>> Nodes;
	for (UEdGraphNode* Node : Graph->Nodes)
	{
		if (Node) Nodes.Add(MakeShared<FJsonValueObject>(NodeToJson(Node)));
	}
	Result->SetArrayField(TEXT("nodes"), Nodes);
	return Result;
}

FPixieJson PixieCmd::Interfaces(const FPixieJson& Req)
{
	FString Error;
	UBlueprint* Blueprint = LoadBlueprint(GetStr(Req, TEXT("blueprint")), Error);
	if (!Blueprint) return ErrorJson(Error);

	const FString Action = Normalize(GetStr(Req, TEXT("action"), TEXT("list")));
	if (Action != TEXT("list"))
	{
		UClass* Interface = ResolveClass(GetStr(Req, TEXT("interface")));
		if (!Interface || !Interface->HasAnyClassFlags(CLASS_Interface))
		{
			return ErrorJson(FString::Printf(TEXT("interface '%s' not found (Blueprint interfaces: pass the /Game/... path)"), *GetStr(Req, TEXT("interface"))));
		}
		FAtomicEdit Edit(UndoTitle(Req, LOCTEXT("PixieInterfaces", "Pixie: edit Blueprint interfaces")));
		Blueprint->Modify();
#if PIXIE_UE_AT_LEAST(5, 1)
		const auto InterfaceId = Interface->GetClassPathName();
#else
		const FName InterfaceId = Interface->GetFName();
#endif
		if (Action == TEXT("add"))
		{
			if (!FBlueprintEditorUtils::ImplementNewInterface(Blueprint, InterfaceId))
			{
				return Edit.Fail(ErrorJson(FString::Printf(TEXT("could not implement %s (already implemented?)"), *Interface->GetName())));
			}
		}
		else if (Action == TEXT("remove"))
		{
			FBlueprintEditorUtils::RemoveInterface(Blueprint, InterfaceId, GetBool(Req, TEXT("keep_functions"), false));
		}
		else
		{
			return Edit.Fail(ErrorJson(TEXT("action must be list, add or remove")));
		}
		FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
	}
	TArray<FString> Names;
	for (const FBPInterfaceDescription& Description : Blueprint->ImplementedInterfaces)
	{
		if (Description.Interface) Names.Add(Description.Interface->GetName());
	}
	FPixieJson Result = MakeOk();
	SetStrings(Result, TEXT("interfaces"), Names);
	return Result;
}

#undef LOCTEXT_NAMESPACE
