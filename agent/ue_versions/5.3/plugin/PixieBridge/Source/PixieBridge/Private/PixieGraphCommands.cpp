// Graph commands: read_graph, find_nodes, edit_graph.
//
// Design rule: nothing the model sends is trusted. Every class / function / event / variable /
// pin / macro name is resolved against live reflection data; unknown names are rejected with
// "hints" built from what really exists, so the assistant corrects itself instead of guessing.

#include "PixieCommands.h"

#include "EdGraph/EdGraph.h"
#include "EdGraph/EdGraphNode.h"
#include "EdGraphNode_Comment.h"
#include "EdGraphSchema_K2.h"
#include "Editor.h"
#include "Engine/Blueprint.h"
#include "Engine/SCS_Node.h"
#include "Engine/SimpleConstructionScript.h"
#include "Components/ActorComponent.h"
#include "GameFramework/Actor.h"
#include "InputCoreTypes.h"
#include "K2Node_AddDelegate.h"
#include "K2Node_BreakStruct.h"
#include "K2Node_CallArrayFunction.h"
#include "K2Node_CallDelegate.h"
#include "K2Node_CallFunction.h"
#include "K2Node_ComponentBoundEvent.h"
#include "K2Node_CustomEvent.h"
#include "K2Node_DynamicCast.h"
#include "K2Node_Event.h"
#include "K2Node_ExecutionSequence.h"
#include "K2Node_IfThenElse.h"
#include "K2Node_InputKey.h"
#include "K2Node_EnhancedInputAction.h"
#include "InputAction.h"
#include "K2Node_MacroInstance.h"
#include "K2Node_MakeStruct.h"
#include "K2Node_Self.h"
#include "K2Node_SpawnActorFromClass.h"
#include "K2Node_VariableGet.h"
#include "K2Node_VariableSet.h"
#include "Kismet2/BlueprintEditorUtils.h"
#include "Kismet2/KismetEditorUtilities.h"
#include "ScopedTransaction.h"
#include "UObject/UObjectIterator.h"

#define LOCTEXT_NAMESPACE "PixieBridge"

using namespace Pixie;

namespace
{
const TCHAR* StandardMacrosPath = TEXT("/Engine/EditorBlueprintResources/StandardMacros.StandardMacros");

// Libraries preferred when a bare function name exists in several classes.
const TCHAR* PreferredLibraries[] = {
	TEXT("KismetSystemLibrary"), TEXT("KismetMathLibrary"), TEXT("GameplayStatics"), TEXT("KismetStringLibrary"),
	TEXT("KismetArrayLibrary"), TEXT("KismetTextLibrary"), TEXT("BlueprintMapLibrary"), TEXT("BlueprintSetLibrary"),
};

bool IsPreferredLibrary(const FString& ClassName)
{
	for (const TCHAR* Library : PreferredLibraries)
	{
		if (ClassName == Library) return true;
	}
	return false;
}

// ------------------------------------------------------------------------------------
// Reflection helpers
// ------------------------------------------------------------------------------------

bool IsUsableClass(const UClass* Class)
{
	if (!Class || Class->HasAnyClassFlags(CLASS_Deprecated | CLASS_NewerVersionExists))
	{
		return false;
	}
	const FString Name = Class->GetName();
	return !(Name.StartsWith(TEXT("SKEL_")) || Name.StartsWith(TEXT("REINST_")) || Name.StartsWith(TEXT("TRASHCLASS_")) ||
		Name.StartsWith(TEXT("HOTRELOADED_")) || Name.StartsWith(TEXT("PLACEHOLDER")));
}

bool IsCallable(const UFunction* Function)
{
	return Function && Function->HasAnyFunctionFlags(FUNC_BlueprintCallable | FUNC_BlueprintPure) &&
		!Function->HasAnyFunctionFlags(FUNC_Delegate) &&
		!Function->HasMetaData(FBlueprintMetadata::MD_BlueprintInternalUseOnly) &&
		!Function->HasMetaData(FBlueprintMetadata::MD_DeprecatedFunction);
}

FString DisplayName(const UField* Field)
{
	const FString Meta = Field ? Field->GetMetaData(TEXT("DisplayName")) : FString();
	return Meta.IsEmpty() && Field ? FName::NameToDisplayString(Field->GetName(), false) : Meta;
}

UFunction* FindFunctionLoose(UClass* Class, const FString& Name)
{
	if (!Class || Name.IsEmpty())
	{
		return nullptr;
	}
	if (UFunction* Function = Class->FindFunctionByName(FName(*Name)))
	{
		return Function;
	}
	const FString N = Normalize(Name);
	for (TFieldIterator<UFunction> It(Class, EFieldIteratorFlags::IncludeSuper); It; ++It)
	{
		if (Normalize(It->GetName()) == N || Normalize(It->GetMetaData(TEXT("DisplayName"))) == N)
		{
			return *It;
		}
	}
	return nullptr;
}

FString FunctionRef(const UFunction* Function)
{
	return FString::Printf(TEXT("%s.%s"), *Function->GetOwnerClass()->GetName(), *Function->GetName());
}

FString Signature(const UFunction* Function)
{
	TArray<FString> In, Out;
	const FString WorldContext = Function->GetMetaData(FBlueprintMetadata::MD_WorldContext);
	for (TFieldIterator<FProperty> It(Function); It && It->HasAnyPropertyFlags(CPF_Parm); ++It)
	{
		FEdGraphPinType Type;
		K2()->ConvertPropertyToPinType(*It, Type);
		const FString Item = FString::Printf(TEXT("%s:%s"), *It->GetName(), *PinTypeToString(Type));
		const bool bOut = It->HasAnyPropertyFlags(CPF_ReturnParm) ||
			(It->HasAnyPropertyFlags(CPF_OutParm) && !It->HasAnyPropertyFlags(CPF_ReferenceParm));
		if (bOut)
		{
			Out.Add(Item);
		}
		else if (It->GetName() != WorldContext)
		{
			In.Add(Item);
		}
	}
	FString Sig = FString::Printf(TEXT("(%s)"), *FString::Join(In, TEXT(", ")));
	if (Out.Num() > 0)
	{
		Sig += TEXT(" -> ") + FString::Join(Out, TEXT(", "));
	}
	return Sig;
}

UClass* SelfClass(UBlueprint* Blueprint)
{
	return Blueprint->SkeletonGeneratedClass ? Blueprint->SkeletonGeneratedClass : Blueprint->GeneratedClass;
}

UFunction* ResolveFunction(UBlueprint* Blueprint, const FString& InSpec, FString& OutError, TArray<FString>& OutHints)
{
	FString Spec = InSpec.TrimStartAndEnd().Replace(TEXT("::"), TEXT("."));
	if (Spec.IsEmpty())
	{
		OutError = TEXT("'function' is required, e.g. KismetSystemLibrary.PrintString (look it up with ue_bp_find_nodes)");
		return nullptr;
	}
	FString ClassPart, FuncPart = Spec;
	Spec.Split(TEXT("."), &ClassPart, &FuncPart, ESearchCase::IgnoreCase, ESearchDir::FromEnd);

	if (!ClassPart.IsEmpty() && Normalize(ClassPart) != TEXT("self"))
	{
		UClass* Class = ResolveClass(ClassPart);
		if (!Class)
		{
			OutError = FString::Printf(TEXT("class '%s' not found"), *ClassPart);
			return nullptr;
		}
		UFunction* Function = FindFunctionLoose(Class, FuncPart);
		if (!IsCallable(Function))
		{
			TArray<FString> Names;
			for (TFieldIterator<UFunction> It(Class, EFieldIteratorFlags::IncludeSuper); It; ++It)
			{
				if (IsCallable(*It)) Names.AddUnique(FunctionRef(*It));
			}
			OutError = Function
				? FString::Printf(TEXT("%s is not callable from Blueprints"), *FunctionRef(Function))
				: FString::Printf(TEXT("function '%s' not found on %s"), *FuncPart, *Class->GetName());
			OutHints = Suggest(FuncPart, Names);
			return nullptr;
		}
		return Function;
	}

	if (UFunction* Own = FindFunctionLoose(SelfClass(Blueprint), FuncPart))
	{
		if (IsCallable(Own))
		{
			return Own;
		}
	}
	// A function or custom event added earlier in this same batch is not in the skeleton class yet:
	// refresh the skeleton once and look again.
	{
		bool bDeclaredHere = FindGraph(Blueprint, FuncPart) != nullptr;
		TArray<UK2Node_CustomEvent*> CustomEvents;
		FBlueprintEditorUtils::GetAllNodesOfClass(Blueprint, CustomEvents);
		for (const UK2Node_CustomEvent* Event : CustomEvents)
		{
			bDeclaredHere |= Event->CustomFunctionName.ToString().Equals(FuncPart, ESearchCase::IgnoreCase);
		}
		if (bDeclaredHere)
		{
			FKismetEditorUtilities::GenerateBlueprintSkeleton(Blueprint, true);
			if (UFunction* Own = FindFunctionLoose(SelfClass(Blueprint), FuncPart))
			{
				if (IsCallable(Own))
				{
					return Own;
				}
			}
		}
	}

	const FString N = Normalize(FuncPart);
	TArray<UFunction*> Found;
	for (TObjectIterator<UClass> ClassIt; ClassIt; ++ClassIt)
	{
		if (!IsUsableClass(*ClassIt)) continue;
		for (TFieldIterator<UFunction> It(*ClassIt, EFieldIteratorFlags::ExcludeSuper); It; ++It)
		{
			if (IsCallable(*It) && (Normalize(It->GetName()) == N || Normalize(It->GetMetaData(TEXT("DisplayName"))) == N))
			{
				Found.Add(*It);
			}
		}
	}
	if (Found.Num() == 1)
	{
		return Found[0];
	}
	if (Found.Num() > 1)
	{
		for (const TCHAR* Library : PreferredLibraries)
		{
			for (UFunction* Function : Found)
			{
				if (Function->GetOwnerClass()->GetName() == Library) return Function;
			}
		}
		for (UFunction* Function : Found)
		{
			OutHints.Add(FunctionRef(Function));
			if (OutHints.Num() >= 10) break;
		}
		OutError = FString::Printf(TEXT("'%s' exists in several classes: pass 'Class.Function'"), *FuncPart);
		return nullptr;
	}
	// Typo? Offer the real functions whose names are within a couple of letters.
	TArray<TPair<int32, FString>> Close;
	for (TObjectIterator<UClass> ClassIt; ClassIt; ++ClassIt)
	{
		if (!IsUsableClass(*ClassIt)) continue;
		if (ClassIt->HasAnyClassFlags(CLASS_CompiledFromBlueprint) && *ClassIt != SelfClass(Blueprint)) continue;
		for (TFieldIterator<UFunction> It(*ClassIt, EFieldIteratorFlags::ExcludeSuper); It; ++It)
		{
			if (!IsCallable(*It)) continue;
			const FString Candidate = Normalize(It->GetName());
			if (IsTypo(N, Candidate))
			{
				const int32 Bonus = IsPreferredLibrary(ClassIt->GetName()) ? 0 : 10;
				Close.Add(TPair<int32, FString>(EditDistance(N, Candidate) * 100 + Bonus, FunctionRef(*It)));
			}
		}
	}
	Close.Sort([](const TPair<int32, FString>& A, const TPair<int32, FString>& B) { return A.Key < B.Key; });
	for (const TPair<int32, FString>& Item : Close)
	{
		OutHints.AddUnique(Item.Value);
		if (OutHints.Num() >= 8) break;
	}
	OutError = FString::Printf(TEXT("no Blueprint-callable function '%s' found%s"), *FuncPart,
		OutHints.Num() > 0 ? TEXT(" (did you mean one of the hints?)") : TEXT(": search with ue_bp_find_nodes"));
	return nullptr;
}

/** Overridable events of the parent class and of implemented interfaces. */
TArray<UFunction*> EventCandidates(UBlueprint* Blueprint)
{
	TArray<UFunction*> Out;
	TArray<UClass*> Sources;
	if (Blueprint->ParentClass) Sources.Add(Blueprint->ParentClass);
	for (const FBPInterfaceDescription& Interface : Blueprint->ImplementedInterfaces)
	{
		if (Interface.Interface) Sources.Add(Interface.Interface.Get());
	}
	for (UClass* Source : Sources)
	{
		for (TFieldIterator<UFunction> It(Source, EFieldIteratorFlags::IncludeSuper); It; ++It)
		{
			if (It->HasAnyFunctionFlags(FUNC_BlueprintEvent) && !It->HasAnyFunctionFlags(FUNC_Delegate))
			{
				Out.AddUnique(*It);
			}
		}
	}
	return Out;
}

bool HasOutputs(const UFunction* Function)
{
	// Same rule as Signature(): a const-ref parameter (ACharacter::OnLanded(const FHitResult& Hit)) carries
	// CPF_OutParm too, but it is an input. Only a return value or a by-value out param makes it a function.
	for (TFieldIterator<FProperty> It(Function); It && It->HasAnyPropertyFlags(CPF_Parm); ++It)
	{
		if (It->HasAnyPropertyFlags(CPF_ReturnParm) ||
			(It->HasAnyPropertyFlags(CPF_OutParm) && !It->HasAnyPropertyFlags(CPF_ReferenceParm)))
		{
			return true;
		}
	}
	return false;
}

// Components of the Blueprint (own and inherited) that have a Blueprint-assignable event with this name.
TArray<FString> ComponentsWithEvent(UBlueprint* Blueprint, const FString& EventName)
{
	TArray<FString> Out;
	const FString N = Normalize(EventName);
	UClass* Class = SelfClass(Blueprint);
	if (!Class || N.IsEmpty()) return Out;
	for (TFieldIterator<FObjectProperty> It(Class, EFieldIteratorFlags::IncludeSuper); It; ++It)
	{
		if (!It->PropertyClass || !It->PropertyClass->IsChildOf(UActorComponent::StaticClass())) continue;
		for (TFieldIterator<FMulticastDelegateProperty> D(It->PropertyClass, EFieldIteratorFlags::IncludeSuper); D; ++D)
		{
			if (D->HasAnyPropertyFlags(CPF_BlueprintAssignable) && Normalize(D->GetName()) == N)
			{
				Out.AddUnique(It->GetName());
				break;
			}
		}
	}
	return Out;
}

UFunction* ResolveEvent(UBlueprint* Blueprint, const FString& InName, TArray<FString>& OutHints)
{
	FString Name = InName.TrimStartAndEnd();
	Name.RemoveFromStart(TEXT("Event "), ESearchCase::IgnoreCase);
	const FString N = Normalize(Name);
	TArray<FString> All;
	for (UFunction* Function : EventCandidates(Blueprint))
	{
		const FString FN = Normalize(Function->GetName());
		const FString DN = Normalize(Function->GetMetaData(TEXT("DisplayName")));
		if (FN == N || FN == TEXT("receive") + N || DN == N || DN == TEXT("event") + N)
		{
			return Function;
		}
		All.Add(Function->GetName());
	}
	// "BeginPaly" -> ReceiveBeginPlay: compare typos without the engine's "Receive" prefix.
	for (const FString& Candidate : All)
	{
		FString Short = Normalize(Candidate);
		Short.RemoveFromStart(TEXT("receive"));
		if (IsTypo(N, Short)) OutHints.AddUnique(Candidate);
	}
	for (const FString& Hint : Suggest(Name, All)) OutHints.AddUnique(Hint);
	return nullptr;
}

FProperty* FindMemberProperty(UBlueprint* Blueprint, UClass* Owner, const FString& Name)
{
	auto Lookup = [&Name](UClass* Class) -> FProperty*
	{
		if (!Class) return nullptr;
		if (FProperty* Exact = FindFProperty<FProperty>(Class, FName(*Name))) return Exact;
		const FString N = Normalize(Name);
		for (TFieldIterator<FProperty> It(Class, EFieldIteratorFlags::IncludeSuper); It; ++It)
		{
			if (Normalize(It->GetName()) == N) return *It;
		}
		return nullptr;
	};
	FProperty* Found = Lookup(Owner);
	if (!Found && Blueprint && Owner == SelfClass(Blueprint))
	{
		// A variable/component added a moment ago may not be in the skeleton class yet.
		FKismetEditorUtilities::GenerateBlueprintSkeleton(Blueprint, true);
		Found = Lookup(SelfClass(Blueprint));
	}
	return Found;
}

TArray<FString> MemberNames(UBlueprint* Blueprint)
{
	TArray<FString> Names;
	for (const FBPVariableDescription& Var : Blueprint->NewVariables)
	{
		Names.Add(Var.VarName.ToString());
	}
	if (Blueprint->SimpleConstructionScript)
	{
		for (USCS_Node* Node : Blueprint->SimpleConstructionScript->GetAllNodes())
		{
			if (Node) Names.Add(Node->GetVariableName().ToString());
		}
	}
	return Names;
}

UEdGraph* FindMacroGraph(UBlueprint* Blueprint, const FString& Name, TArray<FString>& OutHints)
{
	TArray<UEdGraph*> Candidates = Blueprint->MacroGraphs;
	if (UBlueprint* Standard = LoadObject<UBlueprint>(nullptr, StandardMacrosPath))
	{
		Candidates.Append(Standard->MacroGraphs);
	}
	const FString N = Normalize(Name);
	TArray<FString> Names;
	for (UEdGraph* Graph : Candidates)
	{
		if (!Graph) continue;
		if (Normalize(Graph->GetName()) == N) return Graph;
		Names.Add(Graph->GetName());
	}
	OutHints = Suggest(Name, Names);
	if (OutHints.Num() == 0) OutHints = Names;
	return nullptr;
}

UFunction* NativeStructFunction(UScriptStruct* Struct, const FName& MetaKey)
{
	FString Path = Struct ? Struct->GetMetaData(MetaKey) : FString();
	// UE 5.0 writes "Engine.KismetMathLibrary.MakeVector"; 5.1+ write "/Script/Engine.KismetMathLibrary.MakeVector".
	if (!Path.IsEmpty() && !Path.StartsWith(TEXT("/")))
	{
		Path = TEXT("/Script/") + Path;
	}
	FString ClassPath, FuncName;
	if (Path.IsEmpty() || !Path.Split(TEXT("."), &ClassPath, &FuncName, ESearchCase::IgnoreCase, ESearchDir::FromEnd))
	{
		return nullptr;
	}
	UClass* Class = ResolveClass(ClassPath);
	return Class ? Class->FindFunctionByName(FName(*FuncName)) : nullptr;
}

// ------------------------------------------------------------------------------------
// Pin defaults
// ------------------------------------------------------------------------------------

// "[0,0,1800]", "(X=0,Y=0,Z=1800)", "x: 0 y: 0 z: 1800", "0 0 1800" -> "0,0,1800" (the K2 default text of
// vector/rotator pins). Keys are the field names in order: X,Y,Z / Pitch,Yaw,Roll (P,Y,R accepted).
FString NormalizeTupleText(const FString& In, const TArray<FString>& Keys)
{
	FString S = In;
	for (const TCHAR C : { TEXT('['), TEXT(']'), TEXT('('), TEXT(')'), TEXT('{'), TEXT('}'), TEXT('"'), TEXT('\'') })
	{
		S.ReplaceCharInline(C, TEXT(' '));
	}
	S.ReplaceInline(TEXT(":"), TEXT("="));
	S.ReplaceInline(TEXT(","), TEXT(" "));
	S.ReplaceInline(TEXT(";"), TEXT(" "));
	while (S.ReplaceInline(TEXT(" ="), TEXT("=")) > 0) {}
	while (S.ReplaceInline(TEXT("= "), TEXT("=")) > 0) {}
	TArray<FString> Tokens;
	S.ParseIntoArrayWS(Tokens);
	TArray<FString> Values;
	Values.Init(TEXT("0"), Keys.Num());
	int32 Positional = 0;
	for (const FString& Token : Tokens)
	{
		FString Key, Num = Token;
		if (Token.Split(TEXT("="), &Key, &Num))
		{
			Key = Key.ToLower();
			int32 Index = INDEX_NONE;
			for (int32 K = 0; K < Keys.Num(); ++K)
			{
				const FString Full = Keys[K].ToLower();
				if (Key == Full || (Key.Len() == 1 && Full.StartsWith(Key))) { Index = K; break; }
			}
			if (Index == INDEX_NONE || !FCString::IsNumeric(*Num)) return In;
			Values[Index] = Num;
		}
		else
		{
			if (!FCString::IsNumeric(*Num) || Positional >= Keys.Num()) return In;
			Values[Positional++] = Num;
		}
	}
	return Tokens.Num() > 0 ? FString::Join(Values, TEXT(",")) : In;
}

bool SetPinDefault(UEdGraphPin* Pin, const TSharedPtr<FJsonValue>& Value, FString& OutError)
{
	const FName Cat = Pin->PinType.PinCategory;
	if (Pin->Direction != EGPD_Input || Cat == UEdGraphSchema_K2::PC_Exec)
	{
		OutError = FString::Printf(TEXT("pin '%s' cannot hold a value (only data input pins can)"), *Pin->PinName.ToString());
		return false;
	}
	if (Pin->PinType.IsContainer())
	{
		OutError = TEXT("array/set/map pins have no inline value: connect a Make Array node or a variable instead");
		return false;
	}
	FString V = JsonValueToString(Value).TrimStartAndEnd();
	const bool bNone = V.IsEmpty() || V.Equals(TEXT("none"), ESearchCase::IgnoreCase) || V.Equals(TEXT("null"), ESearchCase::IgnoreCase);

	if (Cat == UEdGraphSchema_K2::PC_Object || Cat == UEdGraphSchema_K2::PC_Class || Cat == UEdGraphSchema_K2::PC_SoftObject ||
		Cat == UEdGraphSchema_K2::PC_SoftClass || Cat == UEdGraphSchema_K2::PC_Interface)
	{
		const bool bClass = Cat == UEdGraphSchema_K2::PC_Class || Cat == UEdGraphSchema_K2::PC_SoftClass;
		UObject* Obj = bNone ? nullptr : (bClass ? static_cast<UObject*>(ResolveClass(V)) : ResolveAssetObject(V));
		if (!bNone && !Obj)
		{
			OutError = FString::Printf(TEXT("%s '%s' not found (use the exact /Game/... path from ue_find_assets)"), bClass ? TEXT("class") : TEXT("asset"), *V);
			return false;
		}
		if (Cat == UEdGraphSchema_K2::PC_SoftObject || Cat == UEdGraphSchema_K2::PC_SoftClass)
		{
			K2()->TrySetDefaultValue(*Pin, Obj ? Obj->GetPathName() : FString());
		}
		else
		{
			K2()->TrySetDefaultObject(*Pin, Obj);
		}
		return true;
	}
	if (Cat == UEdGraphSchema_K2::PC_Text)
	{
		K2()->TrySetDefaultText(*Pin, FText::FromString(V));
		return true;
	}
	if (UEnum* Enum = Cast<UEnum>(Pin->PinType.PinSubCategoryObject.Get()))
	{
		const FString N = Normalize(V);
		TArray<FString> Names;
		bool bMatched = false;
		for (int32 Index = 0; Index < Enum->NumEnums() - 1; ++Index)
		{
			const FString Short = Enum->GetNameStringByIndex(Index);
			Names.Add(Short);
			if (Normalize(Short) == N || Normalize(Enum->GetDisplayNameTextByIndex(Index).ToString()) == N)
			{
				V = Short;
				bMatched = true;
				break;
			}
		}
		if (!bMatched)
		{
			OutError = FString::Printf(TEXT("'%s' is not a value of %s. Values: %s"), *V, *Enum->GetName(), *FString::Join(Names, TEXT(", ")));
			return false;
		}
	}
	if (Cat == UEdGraphSchema_K2::PC_Boolean)
	{
		V = (V.Equals(TEXT("true"), ESearchCase::IgnoreCase) || V == TEXT("1")) ? TEXT("true") : TEXT("false");
	}
	if (Cat == UEdGraphSchema_K2::PC_Struct && !(Value.IsValid() && Value->Type == EJson::Array))
	{
		const UObject* Struct = Pin->PinType.PinSubCategoryObject.Get();
		if (Struct == TBaseStructure<FVector>::Get())
		{
			V = NormalizeTupleText(V, { TEXT("X"), TEXT("Y"), TEXT("Z") });
		}
		else if (Struct == TBaseStructure<FRotator>::Get())
		{
			V = NormalizeTupleText(V, { TEXT("Pitch"), TEXT("Yaw"), TEXT("Roll") });
		}
		else if (Struct == TBaseStructure<FVector2D>::Get())
		{
			V = NormalizeTupleText(V, { TEXT("X"), TEXT("Y") });
		}
	}
	if (Cat == UEdGraphSchema_K2::PC_Struct && Value.IsValid() && Value->Type == EJson::Array)
	{
		const UObject* Struct = Pin->PinType.PinSubCategoryObject.Get();
		// Vector / rotator pins store "X,Y,Z" / "Pitch,Yaw,Roll"; other structs use export text.
		if (Struct != TBaseStructure<FVector>::Get() && Struct != TBaseStructure<FRotator>::Get() &&
			Struct != TBaseStructure<FVector2D>::Get())
		{
			V = JsonToPropertyText(Value, Pin->PinType);
		}
	}
	const FString Problem = K2()->IsPinDefaultValid(Pin, V, nullptr, FText::GetEmpty());
	if (!Problem.IsEmpty())
	{
		OutError = FString::Printf(TEXT("invalid value '%s' for pin '%s' (%s): %s"), *V, *Pin->PinName.ToString(),
			*PinTypeToString(Pin->PinType), *Problem);
		return false;
	}
	K2()->TrySetDefaultValue(*Pin, V);
	return true;
}

// ------------------------------------------------------------------------------------
// Edit context
// ------------------------------------------------------------------------------------

struct FEditContext
{
	UBlueprint* Blueprint = nullptr;
	UEdGraph* Graph = nullptr;
	TMap<FString, UEdGraphNode*> Refs; // aliases given by the model in this batch ("ref": "n1")
	FVector2D NextPos = FVector2D::ZeroVector;
	TArray<TSharedPtr<FJsonValue>> Created;
	TArray<FString> Warnings;
	int32 Applied = 0;
};

// Exact state of a graph's nodes, pins and links, restored by hand. Used instead of FTransaction::Apply for
// edits recorded in a PRIVATE transaction (commandlets, an outer transaction open): applying such a transaction
// over freshly created and linked nodes crashes the editor in UEdGraphPin::SerializePinArray.
struct FGraphSnapshot
{
	struct FLink
	{
		TWeakObjectPtr<UEdGraphNode> Node;
		FGuid PinId;
		FName PinName;
	};
	struct FPinState
	{
		FGuid PinId;
		FName Name;
		EEdGraphPinDirection Direction = EGPD_Input;
		FString DefaultValue;
		TWeakObjectPtr<UObject> DefaultObject;
		FText DefaultText;
		TArray<FLink> Links;
	};
	struct FNodeState
	{
		TWeakObjectPtr<UEdGraphNode> Node;
		int32 X = 0;
		int32 Y = 0;
		FString Comment;
		bool bCommentBubble = false;
		ENodeEnabledState Enabled = ENodeEnabledState::Enabled;
		TArray<FPinState> Pins;
	};

	UBlueprint* Blueprint = nullptr;
	UEdGraph* Graph = nullptr;
	TArray<FNodeState> Nodes;

	void Capture(UBlueprint* InBlueprint, UEdGraph* InGraph)
	{
		Blueprint = InBlueprint;
		Graph = InGraph;
		Nodes.Reset();
		for (UEdGraphNode* Node : Graph->Nodes)
		{
			if (!Node) continue;
			FNodeState& State = Nodes.AddDefaulted_GetRef();
			State.Node = Node;
			State.X = Node->NodePosX;
			State.Y = Node->NodePosY;
			State.Comment = Node->NodeComment;
			State.bCommentBubble = Node->bCommentBubbleVisible;
			State.Enabled = Node->GetDesiredEnabledState();
			for (UEdGraphPin* Pin : Node->Pins)
			{
				if (!Pin) continue;
				FPinState& P = State.Pins.AddDefaulted_GetRef();
				P.PinId = Pin->PinId;
				P.Name = Pin->PinName;
				P.Direction = Pin->Direction;
				P.DefaultValue = Pin->DefaultValue;
				P.DefaultObject = Pin->DefaultObject;
				P.DefaultText = Pin->DefaultTextValue;
				for (UEdGraphPin* Other : Pin->LinkedTo)
				{
					if (Other && Other->GetOwningNodeUnchecked())
					{
						P.Links.Add({ Other->GetOwningNode(), Other->PinId, Other->PinName });
					}
				}
			}
		}
	}

	static UEdGraphPin* FindPin(UEdGraphNode* Node, const FGuid& Id, const FName& Name, EEdGraphPinDirection Direction)
	{
		if (!Node) return nullptr;
		for (UEdGraphPin* Pin : Node->Pins)
		{
			if (Pin && Pin->PinId == Id) return Pin;
		}
		for (UEdGraphPin* Pin : Node->Pins)
		{
			if (Pin && Pin->PinName == Name && (Direction == EGPD_MAX || Pin->Direction == Direction)) return Pin;
		}
		return nullptr;
	}

	void Restore()
	{
		TSet<UEdGraphNode*> Known;
		for (const FNodeState& State : Nodes)
		{
			if (State.Node.IsValid()) Known.Add(State.Node.Get());
		}
		// 1) nodes created by the edit go away
		TArray<UEdGraphNode*> Created;
		for (UEdGraphNode* Node : Graph->Nodes)
		{
			if (Node && !Known.Contains(Node)) Created.Add(Node);
		}
		for (UEdGraphNode* Node : Created)
		{
			Node->BreakAllNodeLinks();
			FBlueprintEditorUtils::RemoveNode(Blueprint, Node, true);
		}
		// 2) nodes removed by the edit come back
		for (const FNodeState& State : Nodes)
		{
			UEdGraphNode* Node = State.Node.Get();
			if (Node && !Graph->Nodes.Contains(Node) && Node->GetOuter() == Graph)
			{
				Graph->AddNode(Node, false, false);
			}
		}
		// 3) pins, links, values and node fields as they were
		for (const FNodeState& State : Nodes)
		{
			UEdGraphNode* Node = State.Node.Get();
			if (!Node || !Graph->Nodes.Contains(Node)) continue;
			Node->NodePosX = State.X;
			Node->NodePosY = State.Y;
			Node->NodeComment = State.Comment;
			Node->bCommentBubbleVisible = State.bCommentBubble;
			Node->SetEnabledState(State.Enabled, false);
			for (const FPinState& P : State.Pins)
			{
				UEdGraphPin* Pin = FindPin(Node, P.PinId, P.Name, P.Direction);
				if (!Pin) continue;
				Pin->DefaultValue = P.DefaultValue;
				Pin->DefaultObject = P.DefaultObject.Get();
				Pin->DefaultTextValue = P.DefaultText;
				TArray<UEdGraphPin*> Wanted;
				for (const FLink& Link : P.Links)
				{
					UEdGraphNode* OtherNode = Link.Node.Get();
					if (!OtherNode || !Graph->Nodes.Contains(OtherNode)) continue;
					if (UEdGraphPin* Other = FindPin(OtherNode, Link.PinId, Link.PinName, EGPD_MAX)) Wanted.Add(Other);
				}
				for (UEdGraphPin* Other : TArray<UEdGraphPin*>(Pin->LinkedTo))
				{
					if (Other && !Wanted.Contains(Other)) Pin->BreakLinkTo(Other);
				}
				for (UEdGraphPin* Other : Wanted)
				{
					if (!Pin->LinkedTo.Contains(Other)) Pin->MakeLinkTo(Other);
				}
			}
		}
		Graph->NotifyGraphChanged();
	}
};

FVector2D InitialPosition(UEdGraph* Graph)
{
	if (!Graph || Graph->Nodes.Num() == 0)
	{
		return FVector2D::ZeroVector;
	}
	int32 MinX = MAX_int32, MaxY = MIN_int32;
	for (const UEdGraphNode* Node : Graph->Nodes)
	{
		if (!Node) continue;
		MinX = FMath::Min(MinX, Node->NodePosX);
		MaxY = FMath::Max(MaxY, Node->NodePosY);
	}
	// New logic goes below what already exists so it never overlaps the user's nodes.
	return FVector2D(MinX == MAX_int32 ? 0 : MinX, MaxY == MIN_int32 ? 0 : MaxY + 300);
}

void PlaceNode(FEditContext& Ctx, UEdGraphNode* Node, const FPixieJson& Op)
{
	const TArray<TSharedPtr<FJsonValue>>* Pos = nullptr;
	double X = Ctx.NextPos.X, Y = Ctx.NextPos.Y;
	if (Op->TryGetArrayField(TEXT("pos"), Pos) && Pos->Num() >= 2)
	{
		X = (*Pos)[0]->AsNumber();
		Y = (*Pos)[1]->AsNumber();
	}
	Node->NodePosX = FMath::RoundToInt(X);
	Node->NodePosY = FMath::RoundToInt(Y);
	Ctx.NextPos = FVector2D(X + 320.0, Y);
}

template <typename T>
T* CreateNode(UEdGraph* Graph, TFunctionRef<void(T*)> Setup)
{
	return SpawnNode<T>(Graph, Setup);
}

UEdGraphNode* ResolveNodeRef(FEditContext& Ctx, const FString& Ref, FString& OutError)
{
	if (UEdGraphNode** Found = Ctx.Refs.Find(Ref.TrimStartAndEnd().ToLower()))
	{
		return *Found;
	}
	return FindNodeById(Ctx.Graph, Ref, OutError);
}

UEdGraphPin* ResolvePinRef(FEditContext& Ctx, const FString& Ref, EEdGraphPinDirection Dir, FString& OutError, TArray<FString>& OutHints)
{
	FString NodePart, PinPart;
	if (!Ref.Split(TEXT("."), &NodePart, &PinPart))
	{
		OutError = FString::Printf(TEXT("pin reference '%s' must look like 'node.pin' (node = id or ref)"), *Ref);
		return nullptr;
	}
	UEdGraphNode* Node = ResolveNodeRef(Ctx, NodePart, OutError);
	if (!Node)
	{
		return nullptr;
	}
	UEdGraphPin* Pin = FindPin(Node, PinPart, Dir);
	if (!Pin)
	{
		OutError = FString::Printf(TEXT("pin '%s' not found on node '%s' (%s)"), *PinPart, *NodePart, *NodeTitle(Node));
		OutHints = PinNames(Node);
	}
	return Pin;
}

void RememberNode(FEditContext& Ctx, const FPixieJson& Op, UEdGraphNode* Node, bool bExisting)
{
	const FString Ref = GetStr(Op, TEXT("ref")).ToLower();
	if (!Ref.IsEmpty())
	{
		Ctx.Refs.Add(Ref, Node);
	}
	FPixieJson Info = MakeShared<FJsonObject>();
	if (!Ref.IsEmpty()) Info->SetStringField(TEXT("ref"), Ref);
	Info->SetStringField(TEXT("id"), NodeId(Node));
	Info->SetStringField(TEXT("title"), NodeTitle(Node));
	if (bExisting) Info->SetBoolField(TEXT("existing"), true);
	if (Node->GetGraph() != Ctx.Graph)
	{
		Info->SetStringField(TEXT("graph"), Node->GetGraph()->GetName());
		Ctx.Warnings.Add(FString::Printf(TEXT("%s already exists in graph '%s': edit that graph to connect it"), *NodeTitle(Node), *Node->GetGraph()->GetName()));
	}
	SetStrings(Info, TEXT("pins"), PinNames(Node));
	Ctx.Created.Add(MakeShared<FJsonValueObject>(Info));
}

void EnableGhostNode(UEdGraphNode* Node)
{
	if (Node && !Node->IsNodeEnabled() && Node->IsAutomaticallyPlacedGhostNode())
	{
		Node->Modify();
		Node->NodeComment.Empty();
		Node->bCommentBubbleVisible = false;
		Node->SetEnabledState(ENodeEnabledState::Enabled, false);
	}
}

bool ParseParams(const FPixieJson& Op, TArray<TPair<FName, FEdGraphPinType>>& Out, FString& OutError)
{
	const TArray<TSharedPtr<FJsonValue>>* Params = nullptr;
	if (!Op->TryGetArrayField(TEXT("params"), Params))
	{
		return true;
	}
	for (const TSharedPtr<FJsonValue>& Item : *Params)
	{
		const FPixieJson P = Item->AsObject();
		const FString Name = GetStr(P, TEXT("name"));
		FEdGraphPinType Type;
		if (Name.IsEmpty() || !ParsePinType(GetStr(P, TEXT("type")), Type, OutError))
		{
			if (Name.IsEmpty()) OutError = TEXT("every param needs 'name' and 'type'");
			return false;
		}
		Out.Add(TPair<FName, FEdGraphPinType>(FName(*Name), Type));
	}
	return true;
}

// ------------------------------------------------------------------------------------
// add_node
// ------------------------------------------------------------------------------------

UEdGraphNode* AddNode(FEditContext& Ctx, const FPixieJson& Op, FString& OutError, TArray<FString>& OutHints)
{
	UBlueprint* Blueprint = Ctx.Blueprint;
	UEdGraph* Graph = Ctx.Graph;
	FString Kind = Normalize(GetStr(Op, TEXT("kind"), TEXT("call_function")));
	UEdGraphNode* Node = nullptr;
	bool bExisting = false;
	FString Component = GetStr(Op, TEXT("component"));
	if (Kind == TEXT("event"))
	{
		// "OnComponentBeginOverlap" is not an event of the actor but of one of its components:
		// models often ask for it as a plain event. Route it to component_event when that is unambiguous.
		TArray<FString> Ignored;
		const FString EventName = GetStr(Op, TEXT("event"));
		if (!Component.IsEmpty() || !ResolveEvent(Blueprint, EventName, Ignored))
		{
			const TArray<FString> Owners = ComponentsWithEvent(Blueprint, EventName);
			if (Component.IsEmpty() && Owners.Num() > 1)
			{
				OutError = FString::Printf(TEXT("'%s' is an event of several components (%s): add \"component\": \"<name>\""),
					*EventName, *FString::Join(Owners, TEXT(", ")));
				OutHints = Owners;
				return nullptr;
			}
			if (!Component.IsEmpty() || Owners.Num() == 1)
			{
				if (Component.IsEmpty()) Component = Owners[0];
				Kind = TEXT("componentevent");
			}
		}
	}

	if (Kind == TEXT("callfunction") || Kind == TEXT("function") || Kind == TEXT("call"))
	{
		UFunction* Function = ResolveFunction(Blueprint, GetStr(Op, TEXT("function")), OutError, OutHints);
		if (!Function) return nullptr;
		if (Function->HasMetaData(FBlueprintMetadata::MD_ArrayParam))
		{
			Node = CreateNode<UK2Node_CallArrayFunction>(Graph, [Function](UK2Node_CallArrayFunction* N) { N->SetFromFunction(Function); });
		}
		else
		{
			Node = CreateNode<UK2Node_CallFunction>(Graph, [Function](UK2Node_CallFunction* N) { N->SetFromFunction(Function); });
		}
	}
	else if (Kind == TEXT("event"))
	{
		UFunction* Event = ResolveEvent(Blueprint, GetStr(Op, TEXT("event")), OutHints);
		if (!Event)
		{
			OutError = FString::Printf(TEXT("event '%s' not found on %s"), *GetStr(Op, TEXT("event")),
				Blueprint->ParentClass ? *Blueprint->ParentClass->GetName() : TEXT("?"));
			return nullptr;
		}
		if (HasOutputs(Event))
		{
			OutError = FString::Printf(TEXT("%s returns a value, so it is overridden as a function: use ue_bp_functions action=override"), *Event->GetName());
			return nullptr;
		}
		if (UK2Node_Event* Existing = FBlueprintEditorUtils::FindOverrideForFunction(Blueprint, Event->GetOwnerClass(), Event->GetFName()))
		{
			EnableGhostNode(Existing);
			Node = Existing;
			bExisting = true;
		}
		else
		{
			Node = CreateNode<UK2Node_Event>(Graph, [Event](UK2Node_Event* N)
			{
				N->EventReference.SetExternalMember(Event->GetFName(), Event->GetOwnerClass());
				N->bOverrideFunction = true;
			});
		}
	}
	else if (Kind == TEXT("customevent"))
	{
		const FString Name = GetStr(Op, TEXT("name"));
		TArray<TPair<FName, FEdGraphPinType>> Params;
		if (Name.IsEmpty())
		{
			OutError = TEXT("custom_event needs 'name'");
			return nullptr;
		}
		if (!ParseParams(Op, Params, OutError)) return nullptr;
		const FName Unique = UniqueKismetName(Blueprint, Name);
		UK2Node_CustomEvent* Custom = CreateNode<UK2Node_CustomEvent>(Graph, [Unique](UK2Node_CustomEvent* N) { N->CustomFunctionName = Unique; });
		for (const TPair<FName, FEdGraphPinType>& Param : Params)
		{
			Custom->CreateUserDefinedPin(Param.Key, Param.Value, EGPD_Output);
		}
		Node = Custom;
	}
	else if (Kind == TEXT("componentevent"))
	{
		const FString EventName = GetStr(Op, TEXT("event"));
		FObjectProperty* CompProp = CastField<FObjectProperty>(FindMemberProperty(Blueprint, SelfClass(Blueprint), Component));
		if (!CompProp)
		{
			OutError = FString::Printf(TEXT("component '%s' not found (compile the Blueprint after adding components)"), *Component);
			OutHints = MemberNames(Blueprint);
			return nullptr;
		}
		FMulticastDelegateProperty* Delegate = nullptr;
		TArray<FString> Names;
		for (TFieldIterator<FMulticastDelegateProperty> It(CompProp->PropertyClass, EFieldIteratorFlags::IncludeSuper); It; ++It)
		{
			if (!It->HasAnyPropertyFlags(CPF_BlueprintAssignable)) continue;
			Names.Add(It->GetName());
			if (Normalize(It->GetName()) == Normalize(EventName)) Delegate = *It;
		}
		if (!Delegate)
		{
			OutError = FString::Printf(TEXT("'%s' is not an event of component %s"), *EventName, *CompProp->GetName());
			OutHints = Suggest(EventName, Names);
			if (OutHints.Num() == 0) OutHints = Names;
			return nullptr;
		}
		if (const UK2Node_ComponentBoundEvent* Existing = FKismetEditorUtilities::FindBoundEventForComponent(Blueprint, Delegate->GetFName(), CompProp->GetFName()))
		{
			Node = const_cast<UK2Node_ComponentBoundEvent*>(Existing);
			bExisting = true;
		}
		else
		{
			Node = CreateNode<UK2Node_ComponentBoundEvent>(Graph, [CompProp, Delegate](UK2Node_ComponentBoundEvent* N)
			{
				N->InitializeComponentBoundEventParams(CompProp, Delegate);
			});
		}
	}
	else if (Kind == TEXT("variableget") || Kind == TEXT("get") || Kind == TEXT("variableset") || Kind == TEXT("set"))
	{
		const FString VarName = GetStr(Op, TEXT("variable"));
		const FString TargetClass = GetStr(Op, TEXT("target_class"));
		UClass* Owner = TargetClass.IsEmpty() ? SelfClass(Blueprint) : ResolveClass(TargetClass);
		if (!Owner)
		{
			OutError = FString::Printf(TEXT("class '%s' not found"), *TargetClass);
			return nullptr;
		}
		FProperty* Prop = FindMemberProperty(Blueprint, Owner, VarName);
		if (!Prop)
		{
			OutError = FString::Printf(TEXT("variable '%s' not found on %s"), *VarName, *Owner->GetName());
			OutHints = Suggest(VarName, MemberNames(Blueprint));
			if (OutHints.Num() == 0) OutHints = MemberNames(Blueprint);
			return nullptr;
		}
		const bool bSelf = TargetClass.IsEmpty();
		const FName PropName = Prop->GetFName();
		if (Kind == TEXT("variableget") || Kind == TEXT("get"))
		{
			Node = CreateNode<UK2Node_VariableGet>(Graph, [bSelf, PropName, Owner](UK2Node_VariableGet* N)
			{
				if (bSelf) N->VariableReference.SetSelfMember(PropName);
				else N->VariableReference.SetExternalMember(PropName, Owner);
			});
		}
		else
		{
			Node = CreateNode<UK2Node_VariableSet>(Graph, [bSelf, PropName, Owner](UK2Node_VariableSet* N)
			{
				if (bSelf) N->VariableReference.SetSelfMember(PropName);
				else N->VariableReference.SetExternalMember(PropName, Owner);
			});
		}
	}
	else if (Kind == TEXT("branch") || Kind == TEXT("if"))
	{
		Node = CreateNode<UK2Node_IfThenElse>(Graph, [](UK2Node_IfThenElse*) {});
	}
	else if (Kind == TEXT("sequence"))
	{
		Node = CreateNode<UK2Node_ExecutionSequence>(Graph, [](UK2Node_ExecutionSequence*) {});
	}
	else if (Kind == TEXT("self"))
	{
		Node = CreateNode<UK2Node_Self>(Graph, [](UK2Node_Self*) {});
	}
	else if (Kind == TEXT("cast"))
	{
		UClass* Class = ResolveClass(GetStr(Op, TEXT("class")));
		if (!Class)
		{
			OutError = FString::Printf(TEXT("cast target class '%s' not found"), *GetStr(Op, TEXT("class")));
			return nullptr;
		}
		Node = CreateNode<UK2Node_DynamicCast>(Graph, [Class](UK2Node_DynamicCast* N) { N->TargetType = Class; });
	}
	else if (Kind == TEXT("macro"))
	{
		UEdGraph* Macro = FindMacroGraph(Blueprint, GetStr(Op, TEXT("macro")), OutHints);
		if (!Macro)
		{
			OutError = FString::Printf(TEXT("macro '%s' not found"), *GetStr(Op, TEXT("macro")));
			return nullptr;
		}
		Node = CreateNode<UK2Node_MacroInstance>(Graph, [Macro](UK2Node_MacroInstance* N) { N->SetMacroGraph(Macro); });
	}
	else if (Kind == TEXT("makestruct") || Kind == TEXT("breakstruct"))
	{
		const bool bMake = Kind == TEXT("makestruct");
		FEdGraphPinType Type;
		if (!ParsePinType(TEXT("struct:") + GetStr(Op, TEXT("struct")), Type, OutError)) return nullptr;
		UScriptStruct* Struct = Cast<UScriptStruct>(Type.PinSubCategoryObject.Get());
		// Engine structs like Vector have native Make/Break functions; use them like the editor does.
		if (UFunction* Native = NativeStructFunction(Struct, bMake ? FBlueprintMetadata::MD_NativeMakeFunction : FBlueprintMetadata::MD_NativeBreakFunction))
		{
			Node = CreateNode<UK2Node_CallFunction>(Graph, [Native](UK2Node_CallFunction* N) { N->SetFromFunction(Native); });
		}
		else if (bMake)
		{
			Node = CreateNode<UK2Node_MakeStruct>(Graph, [Struct](UK2Node_MakeStruct* N) { N->StructType = Struct; });
		}
		else
		{
			Node = CreateNode<UK2Node_BreakStruct>(Graph, [Struct](UK2Node_BreakStruct* N) { N->StructType = Struct; });
		}
	}
	else if (Kind == TEXT("inputkey") || Kind == TEXT("key"))
	{
		const FKey Key(FName(*GetStr(Op, TEXT("key"))));
		if (!Key.IsValid())
		{
			OutError = FString::Printf(TEXT("unknown key '%s'"), *GetStr(Op, TEXT("key")));
			OutHints = { TEXT("SpaceBar"), TEXT("E"), TEXT("LeftMouseButton"), TEXT("LeftShift"), TEXT("Enter"), TEXT("Gamepad_FaceButton_Bottom") };
			return nullptr;
		}
		Node = CreateNode<UK2Node_InputKey>(Graph, [Key](UK2Node_InputKey* N) { N->InputKey = Key; });
	}
	else if (Kind == TEXT("enhancedinput") || Kind == TEXT("enhancedinputaction") || Kind == TEXT("inputaction"))
	{
		// Enhanced Input event (UE 5): exec pins Triggered / Started / Ongoing / Canceled / Completed + ActionValue.
		const FString Path = GetStr(Op, TEXT("action"));
		const UInputAction* Action = Cast<UInputAction>(ResolveAssetObject(Path));
		if (!Action)
		{
			OutError = FString::Printf(TEXT("Input Action '%s' not found: pass its /Game/... path (find it with ue_find_assets class_filter=InputAction, or create it with ue_input action=create_action)"), *Path);
			return nullptr;
		}
		// The engine allows one event node per action in a Blueprint graph: reuse it.
		for (UEdGraphNode* Existing : Graph->Nodes)
		{
			UK2Node_EnhancedInputAction* Found = Cast<UK2Node_EnhancedInputAction>(Existing);
			if (Found && Found->InputAction == Action)
			{
				Node = Found;
				bExisting = true;
				break;
			}
		}
		if (!Node)
		{
			Node = CreateNode<UK2Node_EnhancedInputAction>(Graph, [Action](UK2Node_EnhancedInputAction* N) { N->InputAction = Action; });
		}
	}
	else if (Kind == TEXT("spawnactor"))
	{
		UClass* Class = ResolveClass(GetStr(Op, TEXT("class")), AActor::StaticClass());
		if (!Class)
		{
			OutError = FString::Printf(TEXT("actor class '%s' not found"), *GetStr(Op, TEXT("class")));
			return nullptr;
		}
		Node = CreateNode<UK2Node_SpawnActorFromClass>(Graph, [](UK2Node_SpawnActorFromClass*) {});
		if (UEdGraphPin* ClassPin = FindPin(Node, TEXT("Class"), EGPD_Input))
		{
			K2()->TrySetDefaultObject(*ClassPin, Class); // rebuilds the node with Expose-on-Spawn pins
		}
	}
	else if (Kind == TEXT("calldispatcher") || Kind == TEXT("binddispatcher"))
	{
		const FString Name = GetStr(Op, TEXT("dispatcher"));
		FMulticastDelegateProperty* Delegate = CastField<FMulticastDelegateProperty>(FindMemberProperty(Blueprint, SelfClass(Blueprint), Name));
		if (!Delegate)
		{
			OutError = FString::Printf(TEXT("event dispatcher '%s' not found (create it with ue_bp_functions action=add_dispatcher)"), *Name);
			return nullptr;
		}
		auto Init = [Delegate](UK2Node_BaseMCDelegate* N)
		{
#if PIXIE_UE_AT_LEAST(5, 0)
			N->SetFromProperty(Delegate, true, Delegate->GetOwnerClass());
#else
			N->SetFromProperty(Delegate, true);
#endif
		};
		if (Kind == TEXT("calldispatcher"))
			Node = CreateNode<UK2Node_CallDelegate>(Graph, [&Init](UK2Node_CallDelegate* N) { Init(N); });
		else
			Node = CreateNode<UK2Node_AddDelegate>(Graph, [&Init](UK2Node_AddDelegate* N) { Init(N); });
	}
	else if (Kind == TEXT("comment"))
	{
		const FString Text = GetStr(Op, TEXT("text"), TEXT("Comment"));
		int32 W = GetInt(Op, TEXT("width"), 400), H = GetInt(Op, TEXT("height"), 200);
		Node = CreateNode<UEdGraphNode_Comment>(Graph, [&Text, W, H](UEdGraphNode_Comment* N)
		{
			N->NodeComment = Text;
			N->NodeWidth = W;
			N->NodeHeight = H;
		});
		// Optional: wrap existing nodes.
		const TArray<TSharedPtr<FJsonValue>>* Wrap = nullptr;
		if (Op->TryGetArrayField(TEXT("nodes"), Wrap) && Wrap->Num() > 0)
		{
			int32 MinX = MAX_int32, MinY = MAX_int32, MaxX = MIN_int32, MaxY = MIN_int32;
			for (const TSharedPtr<FJsonValue>& Item : *Wrap)
			{
				FString Ignored;
				if (UEdGraphNode* Inner = ResolveNodeRef(Ctx, Item->AsString(), Ignored))
				{
					MinX = FMath::Min(MinX, Inner->NodePosX);
					MinY = FMath::Min(MinY, Inner->NodePosY);
					MaxX = FMath::Max(MaxX, Inner->NodePosX + 260);
					MaxY = FMath::Max(MaxY, Inner->NodePosY + 160);
				}
			}
			if (MinX != MAX_int32)
			{
				UEdGraphNode_Comment* Comment = CastChecked<UEdGraphNode_Comment>(Node);
				Comment->NodePosX = MinX - 40;
				Comment->NodePosY = MinY - 80;
				Comment->NodeWidth = MaxX - MinX + 80;
				Comment->NodeHeight = MaxY - MinY + 120;
				RememberNode(Ctx, Op, Node, false);
				return Node;
			}
		}
	}
	else
	{
		OutError = FString::Printf(TEXT("unknown node kind '%s'"), *GetStr(Op, TEXT("kind")));
		OutHints = { TEXT("call_function"), TEXT("event"), TEXT("custom_event"), TEXT("component_event"), TEXT("variable_get"),
			TEXT("variable_set"), TEXT("branch"), TEXT("sequence"), TEXT("cast"), TEXT("macro"), TEXT("self"), TEXT("make_struct"),
			TEXT("break_struct"), TEXT("input_key"), TEXT("enhanced_input"), TEXT("spawn_actor"), TEXT("call_dispatcher"), TEXT("bind_dispatcher"), TEXT("comment") };
		return nullptr;
	}

	if (!Node)
	{
		if (OutError.IsEmpty()) OutError = TEXT("node could not be created");
		return nullptr;
	}
	if (!bExisting)
	{
		PlaceNode(Ctx, Node, Op);
	}

	// Inline pin values: {"pins": {"InString": "Hello", "Duration": 2}}
	const TSharedPtr<FJsonObject>* Pins = nullptr;
	if (Op->TryGetObjectField(TEXT("pins"), Pins))
	{
		for (const TPair<FString, TSharedPtr<FJsonValue>>& Entry : (*Pins)->Values)
		{
			UEdGraphPin* Pin = FindPin(Node, Entry.Key, EGPD_Input);
			if (!Pin)
			{
				OutError = FString::Printf(TEXT("node '%s' has no input pin '%s'"), *NodeTitle(Node), *Entry.Key);
				OutHints = PinNames(Node);
				return nullptr;
			}
			if (!SetPinDefault(Pin, Entry.Value, OutError)) return nullptr;
		}
	}
	RememberNode(Ctx, Op, Node, bExisting);
	return Node;
}

// ------------------------------------------------------------------------------------
// other ops
// ------------------------------------------------------------------------------------

bool ApplyOp(FEditContext& Ctx, const FPixieJson& Op, FString& OutError, TArray<FString>& OutHints)
{
	const FString Name = Normalize(GetStr(Op, TEXT("op")));
	if (Name == TEXT("addnode") || Name == TEXT("add"))
	{
		return AddNode(Ctx, Op, OutError, OutHints) != nullptr;
	}
	if (Name == TEXT("connect") || Name == TEXT("link"))
	{
		UEdGraphPin* A = ResolvePinRef(Ctx, GetStr(Op, TEXT("from")), EGPD_Output, OutError, OutHints);
		if (!A) return false;
		UEdGraphPin* B = ResolvePinRef(Ctx, GetStr(Op, TEXT("to")), EGPD_Input, OutError, OutHints);
		if (!B) return false;
		if (A->Direction == EGPD_Input && B->Direction == EGPD_Output)
		{
			Swap(A, B);
		}
		if (A->GetOwningNode()->GetGraph() != B->GetOwningNode()->GetGraph())
		{
			OutError = TEXT("pins belong to different graphs");
			return false;
		}
		const FPinConnectionResponse Response = K2()->CanCreateConnection(A, B);
		if (Response.Response == CONNECT_RESPONSE_DISALLOW)
		{
			OutError = FString::Printf(TEXT("cannot connect %s (%s) -> %s (%s): %s"), *A->PinName.ToString(), *PinTypeToString(A->PinType),
				*B->PinName.ToString(), *PinTypeToString(B->PinType), *Response.Message.ToString());
			return false;
		}
		if (!K2()->TryCreateConnection(A, B))
		{
			OutError = FString::Printf(TEXT("connection %s -> %s was rejected by the schema"), *A->PinName.ToString(), *B->PinName.ToString());
			return false;
		}
		EnableGhostNode(A->GetOwningNode());
		return true;
	}
	if (Name == TEXT("disconnect") || Name == TEXT("unlink") || Name == TEXT("breaklinks"))
	{
		if (Op->HasField(TEXT("pin")))
		{
			UEdGraphPin* Pin = ResolvePinRef(Ctx, GetStr(Op, TEXT("pin")), EGPD_MAX, OutError, OutHints);
			if (!Pin) return false;
			K2()->BreakPinLinks(*Pin, true);
			return true;
		}
		UEdGraphPin* A = ResolvePinRef(Ctx, GetStr(Op, TEXT("from")), EGPD_Output, OutError, OutHints);
		if (!A) return false;
		UEdGraphPin* B = ResolvePinRef(Ctx, GetStr(Op, TEXT("to")), EGPD_Input, OutError, OutHints);
		if (!B) return false;
		K2()->BreakSinglePinLink(A, B);
		return true;
	}
	if (Name == TEXT("setpin") || Name == TEXT("setvalue") || Name == TEXT("setdefault"))
	{
		UEdGraphPin* Pin = ResolvePinRef(Ctx, GetStr(Op, TEXT("pin")), EGPD_Input, OutError, OutHints);
		return Pin && SetPinDefault(Pin, Op->TryGetField(TEXT("value")), OutError);
	}
	if (Name == TEXT("removenode") || Name == TEXT("delete") || Name == TEXT("remove"))
	{
		UEdGraphNode* Node = ResolveNodeRef(Ctx, GetStr(Op, TEXT("node")), OutError);
		if (!Node) return false;
		if (!Node->CanUserDeleteNode())
		{
			OutError = FString::Printf(TEXT("'%s' cannot be deleted"), *NodeTitle(Node));
			return false;
		}
		for (auto It = Ctx.Refs.CreateIterator(); It; ++It)
		{
			if (It.Value() == Node) It.RemoveCurrent();
		}
		FBlueprintEditorUtils::RemoveNode(Ctx.Blueprint, Node, true);
		return true;
	}
	if (Name == TEXT("movenode") || Name == TEXT("move"))
	{
		UEdGraphNode* Node = ResolveNodeRef(Ctx, GetStr(Op, TEXT("node")), OutError);
		if (!Node) return false;
		Node->Modify();
		PlaceNode(Ctx, Node, Op);
		return true;
	}
	if (Name == TEXT("setcomment"))
	{
		UEdGraphNode* Node = ResolveNodeRef(Ctx, GetStr(Op, TEXT("node")), OutError);
		if (!Node) return false;
		Node->Modify();
		Node->NodeComment = GetStr(Op, TEXT("text"));
		Node->bCommentBubbleVisible = !Node->NodeComment.IsEmpty();
		return true;
	}
	OutError = FString::Printf(TEXT("unknown op '%s'"), *GetStr(Op, TEXT("op")));
	OutHints = { TEXT("add_node"), TEXT("connect"), TEXT("disconnect"), TEXT("set_pin"), TEXT("remove_node"), TEXT("move_node"), TEXT("set_comment") };
	return false;
}

// ------------------------------------------------------------------------------------
// find_nodes catalog
// ------------------------------------------------------------------------------------

struct FCatalogEntry
{
	int32 Score = 0;
	FPixieJson Json;
};

struct FSpecialNode
{
	const TCHAR* Kind;
	const TCHAR* Title;
	const TCHAR* Keywords;
	const TCHAR* Usage;
};

const FSpecialNode SpecialNodes[] = {
	{ TEXT("branch"), TEXT("Branch"), TEXT("branch if condition true false bool"), TEXT("{\"kind\":\"branch\"}  pins: execute, Condition, then(True), else(False)") },
	{ TEXT("sequence"), TEXT("Sequence"), TEXT("sequence order then multiple"), TEXT("{\"kind\":\"sequence\"}") },
	{ TEXT("cast"), TEXT("Cast To <Class>"), TEXT("cast convert as type class"), TEXT("{\"kind\":\"cast\",\"class\":\"Character\"}") },
	{ TEXT("self"), TEXT("Get a reference to self"), TEXT("self this reference"), TEXT("{\"kind\":\"self\"}") },
	{ TEXT("custom_event"), TEXT("Custom Event"), TEXT("custom event trigger function"), TEXT("{\"kind\":\"custom_event\",\"name\":\"OnHit\",\"params\":[{\"name\":\"Damage\",\"type\":\"float\"}]}") },
	{ TEXT("variable_get"), TEXT("Get <variable>"), TEXT("get variable read value"), TEXT("{\"kind\":\"variable_get\",\"variable\":\"Health\"}") },
	{ TEXT("variable_set"), TEXT("Set <variable>"), TEXT("set variable write assign value"), TEXT("{\"kind\":\"variable_set\",\"variable\":\"Health\"}") },
	{ TEXT("spawn_actor"), TEXT("Spawn Actor from Class"), TEXT("spawn actor create instantiate"), TEXT("{\"kind\":\"spawn_actor\",\"class\":\"/Game/BP/BP_Bullet\"}") },
	{ TEXT("input_key"), TEXT("Input key event"), TEXT("input key keyboard press release mouse button"), TEXT("{\"kind\":\"input_key\",\"key\":\"SpaceBar\"}") },
	{ TEXT("enhanced_input"), TEXT("Enhanced Input action event"), TEXT("enhanced input action ia triggered started completed mapping"), TEXT("{\"kind\":\"enhanced_input\",\"action\":\"/Game/Input/IA_Jump\"}") },
	{ TEXT("make_struct"), TEXT("Make <Struct>"), TEXT("make struct construct build"), TEXT("{\"kind\":\"make_struct\",\"struct\":\"HitResult\"}") },
	{ TEXT("break_struct"), TEXT("Break <Struct>"), TEXT("break struct split members"), TEXT("{\"kind\":\"break_struct\",\"struct\":\"HitResult\"}") },
	{ TEXT("call_dispatcher"), TEXT("Call event dispatcher"), TEXT("call dispatcher broadcast delegate event"), TEXT("{\"kind\":\"call_dispatcher\",\"dispatcher\":\"OnDied\"}") },
	{ TEXT("bind_dispatcher"), TEXT("Bind event to dispatcher"), TEXT("bind dispatcher delegate subscribe event"), TEXT("{\"kind\":\"bind_dispatcher\",\"dispatcher\":\"OnDied\"}") },
	{ TEXT("comment"), TEXT("Comment"), TEXT("comment note group box"), TEXT("{\"kind\":\"comment\",\"text\":\"Movement\",\"nodes\":[\"n1\",\"n2\"]}") },
};

int32 MatchScore(const TArray<FString>& Tokens, const FString& Name, const FString& Haystack)
{
	const FString Hay = Normalize(Haystack);
	for (const FString& Token : Tokens)
	{
		if (!Hay.Contains(Normalize(Token))) return -1;
	}
	const FString Query = Normalize(FString::Join(Tokens, TEXT("")));
	const FString N = Normalize(Name);
	if (N == Query) return 0;
	if (N.StartsWith(Query)) return 10 + N.Len();
	if (N.Contains(Query)) return 30 + N.Len();
	return 60 + N.Len();
}

} // namespace

// =====================================================================================
// Commands
// =====================================================================================

FPixieJson PixieCmd::ReadGraph(const FPixieJson& Req)
{
	FString Error;
	UBlueprint* Blueprint = LoadBlueprint(GetStr(Req, TEXT("blueprint")), Error);
	if (!Blueprint) return ErrorJson(Error);

	UEdGraph* Graph = FindGraph(Blueprint, GetStr(Req, TEXT("graph")));
	if (!Graph) return ErrorJson(FString::Printf(TEXT("graph '%s' not found"), *GetStr(Req, TEXT("graph"))), GraphNames(Blueprint));

	TArray<UEdGraphNode*> Nodes;
	const FString Focus = GetStr(Req, TEXT("node"));
	if (!Focus.IsEmpty())
	{
		UEdGraphNode* Center = FindNodeById(Graph, Focus, Error);
		if (!Center) return ErrorJson(Error);
		Nodes.Add(Center);
		for (UEdGraphPin* Pin : Center->Pins)
		{
			for (UEdGraphPin* Other : Pin ? Pin->LinkedTo : TArray<UEdGraphPin*>())
			{
				if (Other) Nodes.AddUnique(Other->GetOwningNode());
			}
		}
	}
	else
	{
		for (UEdGraphNode* Node : Graph->Nodes)
		{
			if (Node) Nodes.Add(Node);
		}
		Nodes.Sort([](const UEdGraphNode& A, const UEdGraphNode& B)
		{
			return A.NodePosY / 400 != B.NodePosY / 400 ? A.NodePosY < B.NodePosY : A.NodePosX < B.NodePosX;
		});
	}

	const int32 Offset = FMath::Max(0, GetInt(Req, TEXT("offset"), 0));
	const int32 Limit = FMath::Clamp(GetInt(Req, TEXT("limit"), 40), 1, 150);
	TArray<TSharedPtr<FJsonValue>> Out;
	for (int32 Index = Offset; Index < Nodes.Num() && Out.Num() < Limit; ++Index)
	{
		Out.Add(MakeShared<FJsonValueObject>(NodeToJson(Nodes[Index])));
	}

	FPixieJson Result = MakeOk();
	Result->SetStringField(TEXT("blueprint"), Blueprint->GetPathName());
	Result->SetStringField(TEXT("graph"), Graph->GetName());
	Result->SetStringField(TEXT("graph_kind"), GraphKind(Blueprint, Graph));
	Result->SetNumberField(TEXT("total_nodes"), Nodes.Num());
	Result->SetArrayField(TEXT("nodes"), Out);
	if (Offset + Out.Num() < Nodes.Num())
	{
		Result->SetNumberField(TEXT("next_offset"), Offset + Out.Num());
	}
	return Result;
}

FPixieJson PixieCmd::FindNodes(const FPixieJson& Req)
{
	const FString Query = GetStr(Req, TEXT("query"));
	if (Query.IsEmpty()) return ErrorJson(TEXT("'query' is required, e.g. 'print string', 'set timer', 'line trace'"));
	TArray<FString> Tokens;
	Query.ParseIntoArrayWS(Tokens);
	const int32 Limit = FMath::Clamp(GetInt(Req, TEXT("limit"), 15), 1, 50);
	const FString KindFilter = Normalize(GetStr(Req, TEXT("kind")));
	auto KindAllowed = [&KindFilter](const FString& Kind) { return KindFilter.IsEmpty() || Normalize(Kind) == KindFilter; };

	UBlueprint* Blueprint = nullptr;
	if (!GetStr(Req, TEXT("blueprint")).IsEmpty())
	{
		FString Error;
		Blueprint = LoadBlueprint(GetStr(Req, TEXT("blueprint")), Error);
		if (!Blueprint) return ErrorJson(Error);
	}
	UClass* TargetFilter = GetStr(Req, TEXT("target_class")).IsEmpty() ? nullptr : ResolveClass(GetStr(Req, TEXT("target_class")));

	TArray<FCatalogEntry> Entries;
	auto Add = [&Entries](int32 Score, const FPixieJson& Json) { FCatalogEntry E; E.Score = Score; E.Json = Json; Entries.Add(E); };

	// 1) Special K2 nodes.
	for (const FSpecialNode& Special : SpecialNodes)
	{
		if (!KindAllowed(Special.Kind)) continue;
		const int32 Score = MatchScore(Tokens, Special.Title, FString(Special.Title) + TEXT(" ") + Special.Keywords);
		if (Score < 0) continue;
		FPixieJson J = MakeShared<FJsonObject>();
		J->SetStringField(TEXT("kind"), Special.Kind);
		J->SetStringField(TEXT("title"), Special.Title);
		J->SetStringField(TEXT("add"), Special.Usage);
		Add(Score, J);
	}

	// 2) Standard macros (loops, DoOnce, Gate, IsValid...).
	if (KindAllowed(TEXT("macro")))
	{
		if (UBlueprint* Standard = LoadObject<UBlueprint>(nullptr, StandardMacrosPath))
		{
			for (UEdGraph* Macro : Standard->MacroGraphs)
			{
				if (!Macro) continue;
				const int32 Score = MatchScore(Tokens, Macro->GetName(), Macro->GetName() + TEXT(" macro loop flow control"));
				if (Score < 0) continue;
				FPixieJson J = MakeShared<FJsonObject>();
				J->SetStringField(TEXT("kind"), TEXT("macro"));
				J->SetStringField(TEXT("macro"), Macro->GetName());
				J->SetStringField(TEXT("title"), FName::NameToDisplayString(Macro->GetName(), false));
				Add(Score, J);
			}
		}
	}

	// 3) Context of the given Blueprint: overridable events, own variables/functions, component events.
	if (Blueprint)
	{
		for (UFunction* Event : EventCandidates(Blueprint))
		{
			const bool bFunction = HasOutputs(Event);
			const FString Kind = bFunction ? TEXT("override_function") : TEXT("event");
			if (!KindAllowed(Kind)) continue;
			const int32 Score = MatchScore(Tokens, Event->GetName(), Event->GetName() + TEXT(" ") + DisplayName(Event) + TEXT(" event override"));
			if (Score < 0) continue;
			FPixieJson J = MakeShared<FJsonObject>();
			J->SetStringField(TEXT("kind"), Kind);
			J->SetStringField(bFunction ? TEXT("function") : TEXT("event"), Event->GetName());
			J->SetStringField(TEXT("title"), DisplayName(Event));
			J->SetStringField(TEXT("sig"), Signature(Event));
			Add(Score - 5, J);
		}
		for (const FBPVariableDescription& Var : Blueprint->NewVariables)
		{
			if (Var.VarType.PinCategory == UEdGraphSchema_K2::PC_MCDelegate) continue;
			const int32 Score = MatchScore(Tokens, Var.VarName.ToString(), Var.VarName.ToString() + TEXT(" variable get set"));
			if (Score < 0) continue;
			FPixieJson J = MakeShared<FJsonObject>();
			J->SetStringField(TEXT("kind"), TEXT("variable_get / variable_set"));
			J->SetStringField(TEXT("variable"), Var.VarName.ToString());
			J->SetStringField(TEXT("type"), PinTypeToString(Var.VarType));
			Add(Score - 5, J);
		}
		if (Blueprint->SimpleConstructionScript && KindAllowed(TEXT("component_event")))
		{
			for (USCS_Node* ScsNode : Blueprint->SimpleConstructionScript->GetAllNodes())
			{
				if (!ScsNode || !ScsNode->ComponentClass) continue;
				for (TFieldIterator<FMulticastDelegateProperty> It(ScsNode->ComponentClass, EFieldIteratorFlags::IncludeSuper); It; ++It)
				{
					if (!It->HasAnyPropertyFlags(CPF_BlueprintAssignable)) continue;
					const FString Hay = ScsNode->GetVariableName().ToString() + TEXT(" ") + It->GetName() + TEXT(" component event");
					const int32 Score = MatchScore(Tokens, It->GetName(), Hay);
					if (Score < 0) continue;
					FPixieJson J = MakeShared<FJsonObject>();
					J->SetStringField(TEXT("kind"), TEXT("component_event"));
					J->SetStringField(TEXT("component"), ScsNode->GetVariableName().ToString());
					J->SetStringField(TEXT("event"), It->GetName());
					Add(Score, J);
				}
			}
		}
	}

	// 4) Every Blueprint-callable function in loaded modules.
	if (KindAllowed(TEXT("call_function")))
	{
		for (TObjectIterator<UClass> ClassIt; ClassIt; ++ClassIt)
		{
			UClass* Class = *ClassIt;
			if (!IsUsableClass(Class)) continue;
			if (Class->HasAnyClassFlags(CLASS_CompiledFromBlueprint) && (!Blueprint || Class != Blueprint->SkeletonGeneratedClass)) continue; // other BPs' classes
			if (TargetFilter && !TargetFilter->IsChildOf(Class)) continue; // only members callable on target_class
			const FString ClassName = Class->GetName();
			const bool bPreferred = IsPreferredLibrary(ClassName);
			for (TFieldIterator<UFunction> It(Class, EFieldIteratorFlags::ExcludeSuper); It; ++It)
			{
				UFunction* Function = *It;
				if (!IsCallable(Function)) continue;
				const FString Hay = Function->GetName() + TEXT(" ") + DisplayName(Function) + TEXT(" ") +
					Function->GetMetaData(FBlueprintMetadata::MD_FunctionKeywords) + TEXT(" ") + ClassName;
				int32 Score = MatchScore(Tokens, DisplayName(Function), Hay);
				if (Score < 0) continue;
				if (!bPreferred) Score += 15;
				const bool bSelf = Blueprint && Class == Blueprint->SkeletonGeneratedClass;
				FPixieJson J = MakeShared<FJsonObject>();
				J->SetStringField(TEXT("kind"), TEXT("call_function"));
				J->SetStringField(TEXT("function"), bSelf ? TEXT("self.") + Function->GetName() : FunctionRef(Function));
				J->SetStringField(TEXT("title"), DisplayName(Function));
				J->SetStringField(TEXT("sig"), Signature(Function));
				if (Function->HasAnyFunctionFlags(FUNC_BlueprintPure)) J->SetBoolField(TEXT("pure"), true);
				if (!Function->HasAnyFunctionFlags(FUNC_Static)) J->SetStringField(TEXT("target"), ClassName);
				Add(Score, J);
			}
		}
	}

	Entries.Sort([](const FCatalogEntry& A, const FCatalogEntry& B) { return A.Score < B.Score; });
	TArray<TSharedPtr<FJsonValue>> Results;
	for (int32 Index = 0; Index < Entries.Num() && Results.Num() < Limit; ++Index)
	{
		Results.Add(MakeShared<FJsonValueObject>(Entries[Index].Json));
	}
	FPixieJson Result = MakeOk();
	Result->SetStringField(TEXT("query"), Query);
	Result->SetNumberField(TEXT("total_matches"), Entries.Num());
	Result->SetArrayField(TEXT("results"), Results);
	if (Results.Num() == 0)
	{
		Result->SetStringField(TEXT("note"), TEXT("nothing matched: try fewer or English words (e.g. 'timer', 'trace', 'overlap')"));
	}
	return Result;
}

FPixieJson PixieCmd::EditGraph(const FPixieJson& Req)
{
	FString Error;
	UBlueprint* Blueprint = LoadBlueprint(GetStr(Req, TEXT("blueprint")), Error);
	if (!Blueprint) return ErrorJson(Error);

	UEdGraph* Graph = FindGraph(Blueprint, GetStr(Req, TEXT("graph")));
	if (!Graph) return ErrorJson(FString::Printf(TEXT("graph '%s' not found"), *GetStr(Req, TEXT("graph"))), GraphNames(Blueprint));

	const TArray<TSharedPtr<FJsonValue>>* Ops = nullptr;
	if (!Req->TryGetArrayField(TEXT("ops"), Ops) || Ops->Num() == 0)
	{
		return ErrorJson(TEXT("'ops' must be a non-empty array of operations"));
	}
	const bool bAtomic = GetBool(Req, TEXT("atomic"), true);
	const bool bCompile = GetBool(Req, TEXT("compile"), true);
	// Test hook: exercise the private-transaction path even inside a full editor.
	const bool bForcePrivate = GetBool(Req, TEXT("debug_private_undo"), false);
	const FText Title = UndoTitle(Req, LOCTEXT("PixieEditGraph", "Pixie: edit Blueprint graph"));

	FEditContext Ctx;
	Ctx.Blueprint = Blueprint;
	Ctx.Graph = Graph;
	Ctx.NextPos = InitialPosition(Graph);

	int32 FailedIndex = INDEX_NONE;
	FString FailError;
	TArray<FString> FailHints;
	bool bRolledBack = false;
	FString RollbackProblem;
	bool bUndoable = false;
	{
		// atomic (default): the whole batch is one edit. atomic=false: every op is its own edit,
		// so earlier ops stay but the failing op itself is still reverted (never half a node).
		TUniquePtr<FAtomicEdit> Batch = bAtomic ? MakeUnique<FAtomicEdit>(Title, bForcePrivate) : nullptr;
		FGraphSnapshot Snapshot; // filled only for a private transaction (see FGraphSnapshot)
		if (Batch)
		{
			Blueprint->Modify();
			Graph->Modify();
			bUndoable = Batch->IsUndoableByUser();
			if (!bUndoable) Snapshot.Capture(Blueprint, Graph);
		}
		// Reverts one edit: the engine transaction in a normal editor, the snapshot otherwise.
		auto Revert = [&RollbackProblem](FAtomicEdit& Edit, FGraphSnapshot& Snap) -> bool
		{
			if (Edit.IsUndoableByUser() || !Snap.Graph)
			{
				return Edit.Rollback(RollbackProblem);
			}
			Edit.Discard();
			Snap.Restore();
			return true;
		};
		for (int32 Index = 0; Index < Ops->Num(); ++Index)
		{
			TUniquePtr<FAtomicEdit> Step = bAtomic ? nullptr : MakeUnique<FAtomicEdit>(Title, bForcePrivate);
			FGraphSnapshot StepSnapshot;
			if (Step)
			{
				Blueprint->Modify();
				Graph->Modify();
				bUndoable = Step->IsUndoableByUser();
				if (!bUndoable) StepSnapshot.Capture(Blueprint, Graph);
			}
			const FPixieJson Op = (*Ops)[Index]->AsObject();
			FString OpError;
			TArray<FString> OpHints;
			if (!Op.IsValid())
			{
				OpError = TEXT("every op must be a JSON object");
			}
			else if (ApplyOp(Ctx, Op, OpError, OpHints))
			{
				++Ctx.Applied;
				if (Step) Step->Commit();
				continue;
			}
			FailedIndex = Index;
			FailError = OpError;
			FailHints = OpHints;
			if (Step)
			{
				Revert(*Step, StepSnapshot);
			}
			break;
		}
		if (Batch)
		{
			if (FailedIndex != INDEX_NONE)
			{
				bRolledBack = Revert(*Batch, Snapshot);
			}
			else
			{
				Batch->Commit();
			}
		}
	}
	if (FailedIndex != INDEX_NONE)
	{
		// Nodes and members added during the reverted ops may still sit in the skeleton class.
		FKismetEditorUtilities::GenerateBlueprintSkeleton(Blueprint, true);
	}
	if (!bRolledBack && Ctx.Applied > 0)
	{
		FBlueprintEditorUtils::MarkBlueprintAsModified(Blueprint);
	}

	FString Outcome;
	if (FailedIndex != INDEX_NONE)
	{
		if (bRolledBack)        Outcome = TEXT(" (whole batch rolled back, nothing changed)");
		else if (bAtomic)       Outcome = FString::Printf(TEXT(" (ROLLBACK FAILED: %s. Read the graph before retrying)"), *RollbackProblem);
		else                    Outcome = FString::Printf(TEXT(" (atomic=false: the first %d ops stay applied, the failed op was reverted)"), Ctx.Applied);
	}
	FPixieJson Result = FailedIndex == INDEX_NONE ? MakeOk() : ErrorJson(
		FString::Printf(TEXT("op #%d failed: %s%s"), FailedIndex, *FailError, *Outcome), FailHints);
	Result->SetStringField(TEXT("graph"), Graph->GetName());
	Result->SetNumberField(TEXT("applied"), bRolledBack ? 0 : Ctx.Applied);
	if (Ctx.Applied > 0 && !bRolledBack)
	{
		Result->SetBoolField(TEXT("undoable"), bUndoable);
	}
	if (!bRolledBack)
	{
		Result->SetArrayField(TEXT("nodes"), Ctx.Created);
	}
	if (Ctx.Warnings.Num() > 0)
	{
		SetStrings(Result, TEXT("warnings"), Ctx.Warnings);
	}
	if (bCompile && !bRolledBack && Ctx.Applied > 0)
	{
		Result->SetObjectField(TEXT("compile"), CompileAndCollect(Blueprint));
	}
	return Result;
}

#undef LOCTEXT_NAMESPACE
