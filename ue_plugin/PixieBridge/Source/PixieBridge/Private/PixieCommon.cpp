#include "PixieCommon.h"

#include "EdGraph/EdGraph.h"
#include "EdGraph/EdGraphNode.h"
#include "EdGraphSchema_K2.h"
#include "Editor.h"
#include "Editor/Transactor.h"
#include "Engine/Blueprint.h"
#include "ScopedTransaction.h"
#include "K2Node_CallFunction.h"
#include "K2Node_ComponentBoundEvent.h"
#include "K2Node_CustomEvent.h"
#include "K2Node_Event.h"
#include "K2Node_MacroInstance.h"
#include "K2Node_Variable.h"
#include "Kismet2/BlueprintEditorUtils.h"
#include "Kismet2/Kismet2NameValidators.h"
#include "Misc/PackageName.h"
#include "Policies/CondensedJsonPrintPolicy.h"
#include "Serialization/JsonReader.h"
#include "Serialization/JsonSerializer.h"
#include "Serialization/JsonWriter.h"
#include "UObject/UObjectIterator.h"

namespace Pixie
{
// =====================================================================================
// JSON
// =====================================================================================

FPixieJson MakeOk()
{
	FPixieJson Obj = MakeShared<FJsonObject>();
	Obj->SetBoolField(TEXT("ok"), true);
	return Obj;
}

FPixieJson ErrorJson(const FString& Message, const TArray<FString>& Hints)
{
	FPixieJson Obj = MakeShared<FJsonObject>();
	Obj->SetBoolField(TEXT("ok"), false);
	Obj->SetStringField(TEXT("error"), Message);
	if (Hints.Num() > 0)
	{
		SetStrings(Obj, TEXT("hints"), Hints);
	}
	return Obj;
}

bool IsError(const FPixieJson& Obj)
{
	bool bOk = false;
	return !Obj.IsValid() || !Obj->TryGetBoolField(TEXT("ok"), bOk) || !bOk;
}

FString ToJsonString(const FPixieJson& Obj)
{
	FString Out;
	TSharedRef<TJsonWriter<TCHAR, TCondensedJsonPrintPolicy<TCHAR>>> Writer =
		TJsonWriterFactory<TCHAR, TCondensedJsonPrintPolicy<TCHAR>>::Create(&Out);
	FJsonSerializer::Serialize(Obj.ToSharedRef(), Writer);
	return Out;
}

FPixieJson ParseJson(const FString& Text)
{
	FPixieJson Obj;
	TSharedRef<TJsonReader<TCHAR>> Reader = TJsonReaderFactory<TCHAR>::Create(Text);
	if (!FJsonSerializer::Deserialize(Reader, Obj))
	{
		return nullptr;
	}
	return Obj;
}

FString GetStr(const FPixieJson& Obj, const FString& Key, const FString& Default)
{
	if (!Obj.IsValid() || !Obj->HasField(Key))
	{
		return Default;
	}
	const FString Value = JsonValueToString(Obj->TryGetField(Key)).TrimStartAndEnd();
	return Value.IsEmpty() ? Default : Value;
}

bool HasBool(const FPixieJson& Obj, const FString& Key)
{
	if (!Obj.IsValid() || !Obj->HasField(Key))
	{
		return false;
	}
	const TSharedPtr<FJsonValue> Value = Obj->TryGetField(Key);
	return Value.IsValid() && Value->Type != EJson::Null &&
		!(Value->Type == EJson::String && Value->AsString().TrimStartAndEnd().IsEmpty());
}

bool GetBool(const FPixieJson& Obj, const FString& Key, bool Default)
{
	if (!HasBool(Obj, Key))
	{
		return Default;
	}
	const TSharedPtr<FJsonValue> Value = Obj->TryGetField(Key);
	if (Value->Type == EJson::Boolean)
	{
		return Value->AsBool();
	}
	if (Value->Type == EJson::Number)
	{
		return Value->AsNumber() != 0.0;
	}
	const FString S = Value->AsString().TrimStartAndEnd().ToLower();
	return S == TEXT("true") || S == TEXT("1") || S == TEXT("yes") || S == TEXT("on");
}

int32 GetInt(const FPixieJson& Obj, const FString& Key, int32 Default)
{
	if (!Obj.IsValid() || !Obj->HasField(Key))
	{
		return Default;
	}
	const TSharedPtr<FJsonValue> Value = Obj->TryGetField(Key);
	if (Value->Type == EJson::Number)
	{
		return static_cast<int32>(Value->AsNumber());
	}
	if (Value->Type == EJson::String && Value->AsString().IsNumeric())
	{
		return FCString::Atoi(*Value->AsString());
	}
	return Default;
}

void SetStrings(const FPixieJson& Obj, const FString& Key, const TArray<FString>& Values)
{
	TArray<TSharedPtr<FJsonValue>> Arr;
	for (const FString& V : Values)
	{
		Arr.Add(MakeShared<FJsonValueString>(V));
	}
	Obj->SetArrayField(Key, Arr);
}

static FString NumberToString(double Number)
{
	if (FMath::IsNearlyEqual(Number, FMath::RoundToDouble(Number)) && FMath::Abs(Number) < 9.0e15)
	{
		return FString::Printf(TEXT("%lld"), static_cast<long long>(FMath::RoundToDouble(Number)));
	}
	return FString::SanitizeFloat(Number);
}

FText UndoTitle(const FPixieJson& Req, const FText& Default)
{
	const FString Title = GetStr(Req, TEXT("undo_title")).TrimStartAndEnd();
	return Title.IsEmpty() ? Default : FText::FromString(Title.Left(200));
}

FString JsonValueToString(const TSharedPtr<FJsonValue>& Value)
{
	if (!Value.IsValid())
	{
		return FString();
	}
	switch (Value->Type)
	{
	case EJson::String:
		return Value->AsString();
	case EJson::Number:
		return NumberToString(Value->AsNumber());
	case EJson::Boolean:
		return Value->AsBool() ? TEXT("true") : TEXT("false");
	case EJson::Array:
	{
		TArray<FString> Parts;
		for (const TSharedPtr<FJsonValue>& Item : Value->AsArray())
		{
			Parts.Add(JsonValueToString(Item));
		}
		return FString::Join(Parts, TEXT(","));
	}
	case EJson::Object:
	{
		FString Out;
		TSharedRef<TJsonWriter<TCHAR, TCondensedJsonPrintPolicy<TCHAR>>> Writer =
			TJsonWriterFactory<TCHAR, TCondensedJsonPrintPolicy<TCHAR>>::Create(&Out);
		FJsonSerializer::Serialize(Value->AsObject().ToSharedRef(), Writer);
		return Out;
	}
	default:
		return FString();
	}
}

// =====================================================================================
// Names
// =====================================================================================

FString Normalize(const FString& In)
{
	FString Out;
	Out.Reserve(In.Len());
	for (const TCHAR C : In)
	{
		if (C != TEXT(' ') && C != TEXT('_') && C != TEXT('-'))
		{
			Out.AppendChar(FChar::ToLower(C));
		}
	}
	return Out;
}

int32 EditDistance(const FString& A, const FString& B)
{
	TArray<int32> Prev, Cur;
	Prev.SetNumUninitialized(B.Len() + 1);
	Cur.SetNumUninitialized(B.Len() + 1);
	for (int32 J = 0; J <= B.Len(); ++J) Prev[J] = J;
	for (int32 I = 1; I <= A.Len(); ++I)
	{
		Cur[0] = I;
		for (int32 J = 1; J <= B.Len(); ++J)
		{
			const int32 Cost = A[I - 1] == B[J - 1] ? 0 : 1;
			Cur[J] = FMath::Min3(Prev[J] + 1, Cur[J - 1] + 1, Prev[J - 1] + Cost);
		}
		Swap(Prev, Cur);
	}
	return Prev[B.Len()];
}

bool IsTypo(const FString& NormalizedQuery, const FString& NormalizedCandidate)
{
	const int32 Allowed = FMath::Max(1, FMath::Min(3, NormalizedQuery.Len() / 4));
	return NormalizedQuery.Len() >= 3 && FMath::Abs(NormalizedQuery.Len() - NormalizedCandidate.Len()) <= Allowed &&
		EditDistance(NormalizedQuery, NormalizedCandidate) <= Allowed;
}

TArray<FString> Suggest(const FString& Query, const TArray<FString>& Candidates, int32 Max)
{
	const FString Q = Normalize(Query);
	TArray<TPair<int32, FString>> Scored;
	for (const FString& Candidate : Candidates)
	{
		// "Class.Function" candidates are compared by the part after the last dot.
		FString Short = Candidate;
		int32 Dot = INDEX_NONE;
		if (Candidate.FindLastChar(TEXT('.'), Dot)) Short = Candidate.Mid(Dot + 1);
		const FString C = Normalize(Short);
		int32 Score = -1;
		if (C == Q)                                    Score = 0;
		else if (!Q.IsEmpty() && C.StartsWith(Q))      Score = 1;
		else if (!Q.IsEmpty() && C.Contains(Q))        Score = 2;
		else if (!Q.IsEmpty() && IsTypo(Q, C))         Score = 3; // "PrintStrng" -> "PrintString"
		else if (C.Len() >= 4 && Q.Contains(C))        Score = 4;
		if (Score >= 0)
		{
			Scored.Add(TPair<int32, FString>(Score * 1000 + C.Len(), Candidate));
		}
	}
	Scored.Sort([](const TPair<int32, FString>& A, const TPair<int32, FString>& B) { return A.Key < B.Key; });
	TArray<FString> Out;
	for (const TPair<int32, FString>& Item : Scored)
	{
		Out.AddUnique(Item.Value);
		if (Out.Num() >= Max)
		{
			break;
		}
	}
	return Out;
}

// =====================================================================================
// Assets / types
// =====================================================================================

template <typename T>
static T* FindByShortName(const FString& Name)
{
	if (Name.IsEmpty() || Name.Contains(TEXT(".")) || Name.Contains(TEXT("/")))
	{
		return nullptr;
	}
#if PIXIE_UE_AT_LEAST(5, 1)
	return FindFirstObject<T>(*Name, EFindFirstObjectOptions::NativeFirst);
#else
	return FindObject<T>(ANY_PACKAGE, *Name);
#endif
}

static FString ToObjectPath(const FString& InPath)
{
	FString Path = InPath.TrimStartAndEnd().Replace(TEXT("\\"), TEXT("/"));
	if (Path.IsEmpty())
	{
		return Path;
	}
	if (!Path.StartsWith(TEXT("/")))
	{
		Path = Path.StartsWith(TEXT("Game/")) ? TEXT("/") + Path : TEXT("/Game/") + Path;
	}
	if (!Path.Contains(TEXT(".")))
	{
		Path += TEXT(".") + FPackageName::GetShortName(Path);
	}
	return Path;
}

UObject* ResolveAssetObject(const FString& InPath)
{
	const FString Path = ToObjectPath(InPath);
	return Path.IsEmpty() ? nullptr : LoadObject<UObject>(nullptr, *Path, nullptr, LOAD_NoWarn | LOAD_Quiet);
}

UBlueprint* LoadBlueprint(const FString& InPath, FString& OutError)
{
	const FString Path = ToObjectPath(InPath);
	if (Path.IsEmpty())
	{
		OutError = TEXT("blueprint path is empty");
		return nullptr;
	}
	UObject* Obj = LoadObject<UObject>(nullptr, *Path, nullptr, LOAD_NoWarn | LOAD_Quiet);
	UBlueprint* Blueprint = Cast<UBlueprint>(Obj);
	if (!Blueprint)
	{
		OutError = Obj
			? FString::Printf(TEXT("'%s' is a %s, not a Blueprint"), *Path, *Obj->GetClass()->GetName())
			: FString::Printf(TEXT("Blueprint not found: %s (use ue_find_assets to get the exact /Game/... path)"), *Path);
		return nullptr;
	}
	return Blueprint;
}

UClass* ResolveClass(const FString& InName, UClass* RequiredBase)
{
	const FString Name = InName.TrimStartAndEnd();
	if (Name.IsEmpty())
	{
		return nullptr;
	}
	auto Accept = [RequiredBase](UClass* Class) -> UClass*
	{
		return (Class && (!RequiredBase || Class->IsChildOf(RequiredBase))) ? Class : nullptr;
	};

	if (Name.StartsWith(TEXT("/")))
	{
		// /Script/Engine.Actor, /Game/BP/BP_Enemy, /Game/BP/BP_Enemy.BP_Enemy_C
		if (UClass* Class = LoadObject<UClass>(nullptr, *Name, nullptr, LOAD_NoWarn | LOAD_Quiet))
		{
			return Accept(Class);
		}
		UObject* Obj = ResolveAssetObject(Name);
		if (UBlueprint* Blueprint = Cast<UBlueprint>(Obj))
		{
			return Accept(Blueprint->GeneratedClass);
		}
		return Accept(Cast<UClass>(Obj));
	}

	TArray<FString> Variants;
	Variants.Add(Name);
	if (Name.Len() > 1 && (Name[0] == TEXT('A') || Name[0] == TEXT('U')) && FChar::IsUpper(Name[1]))
	{
		Variants.Add(Name.Mid(1)); // AActor -> Actor
	}
	if (!Name.EndsWith(TEXT("_C")))
	{
		Variants.Add(Name + TEXT("_C")); // loaded Blueprint classes: BP_Enemy -> BP_Enemy_C
	}
	for (const FString& Variant : Variants)
	{
		if (UClass* Class = Accept(FindByShortName<UClass>(Variant)))
		{
			return Class;
		}
	}
	return nullptr;
}

UScriptStruct* ResolveStruct(const FString& InName)
{
	const FString Name = InName.TrimStartAndEnd();
	if (Name.StartsWith(TEXT("/")))
	{
		return Cast<UScriptStruct>(ResolveAssetObject(Name));
	}
	if (UScriptStruct* Struct = FindByShortName<UScriptStruct>(Name))
	{
		return Struct;
	}
	if (Name.Len() > 1 && Name[0] == TEXT('F') && FChar::IsUpper(Name[1]))
	{
		return FindByShortName<UScriptStruct>(Name.Mid(1));
	}
	return nullptr;
}

UEnum* ResolveEnum(const FString& InName)
{
	const FString Name = InName.TrimStartAndEnd();
	if (Name.StartsWith(TEXT("/")))
	{
		return Cast<UEnum>(ResolveAssetObject(Name));
	}
	return FindByShortName<UEnum>(Name);
}

// ---------- pin types ----------

static UScriptStruct* KnownStruct(const FString& Lower)
{
	if (Lower == TEXT("vector") || Lower == TEXT("vector3") || Lower == TEXT("fvector")) return TBaseStructure<FVector>::Get();
	if (Lower == TEXT("vector2d") || Lower == TEXT("vector2"))                              return TBaseStructure<FVector2D>::Get();
	if (Lower == TEXT("rotator") || Lower == TEXT("rotation"))                              return TBaseStructure<FRotator>::Get();
	if (Lower == TEXT("transform"))                                                         return TBaseStructure<FTransform>::Get();
	if (Lower == TEXT("linearcolor"))                                                       return TBaseStructure<FLinearColor>::Get();
	if (Lower == TEXT("color"))                                                             return TBaseStructure<FColor>::Get();
	return nullptr;
}

static bool ParseTerminal(const FString& InText, FEdGraphPinType& Out, FString& OutError)
{
	const FString Text = InText.TrimStartAndEnd();
	const FString Lower = Text.ToLower();
	FString Kind, Arg;
	const bool bHasPrefix = Text.Split(TEXT(":"), &Kind, &Arg);
	Kind = Kind.TrimStartAndEnd().ToLower();
	Arg = Arg.TrimStartAndEnd();

	if (!bHasPrefix)
	{
		if (Lower == TEXT("bool") || Lower == TEXT("boolean"))                              { Out.PinCategory = UEdGraphSchema_K2::PC_Boolean; return true; }
		if (Lower == TEXT("int") || Lower == TEXT("integer") || Lower == TEXT("int32"))     { Out.PinCategory = UEdGraphSchema_K2::PC_Int; return true; }
		if (Lower == TEXT("int64") || Lower == TEXT("long"))                                { Out.PinCategory = UEdGraphSchema_K2::PC_Int64; return true; }
		if (Lower == TEXT("byte") || Lower == TEXT("uint8"))                                { Out.PinCategory = UEdGraphSchema_K2::PC_Byte; return true; }
		if (Lower == TEXT("name"))                                                          { Out.PinCategory = UEdGraphSchema_K2::PC_Name; return true; }
		if (Lower == TEXT("string") || Lower == TEXT("str"))                                { Out.PinCategory = UEdGraphSchema_K2::PC_String; return true; }
		if (Lower == TEXT("text"))                                                          { Out.PinCategory = UEdGraphSchema_K2::PC_Text; return true; }
		if (Lower == TEXT("float") || Lower == TEXT("real") || Lower == TEXT("double"))
		{
#if PIXIE_UE_AT_LEAST(5, 0)
			Out.PinCategory = UEdGraphSchema_K2::PC_Real;
			Out.PinSubCategory = (Lower == TEXT("double")) ? UEdGraphSchema_K2::PC_Double : UEdGraphSchema_K2::PC_Float;
#else
			Out.PinCategory = UEdGraphSchema_K2::PC_Float;
#endif
			return true;
		}
		if (UScriptStruct* Known = KnownStruct(Lower))
		{
			Out.PinCategory = UEdGraphSchema_K2::PC_Struct;
			Out.PinSubCategoryObject = Known;
			return true;
		}
		// Bare type name: struct, then class (object reference), then enum.
		if (UScriptStruct* Struct = ResolveStruct(Text))
		{
			Out.PinCategory = UEdGraphSchema_K2::PC_Struct;
			Out.PinSubCategoryObject = Struct;
			return true;
		}
		if (UClass* Class = ResolveClass(Text))
		{
			Out.PinCategory = Class->HasAnyClassFlags(CLASS_Interface) ? UEdGraphSchema_K2::PC_Interface : UEdGraphSchema_K2::PC_Object;
			Out.PinSubCategoryObject = Class;
			return true;
		}
		if (UEnum* Enum = ResolveEnum(Text))
		{
			Out.PinCategory = UEdGraphSchema_K2::PC_Byte;
			Out.PinSubCategoryObject = Enum;
			return true;
		}
		OutError = FString::Printf(TEXT("Unknown type '%s'. Use bool/int/float/string/name/text/vector/rotator/transform, "
			"object:<Class>, class:<Class>, struct:<Struct>, enum:<Enum>, array<T>, set<T>, map<K,V>."), *Text);
		return false;
	}

	if (Kind == TEXT("object") || Kind == TEXT("obj") || Kind == TEXT("class") || Kind == TEXT("softobject") ||
		Kind == TEXT("softclass") || Kind == TEXT("interface"))
	{
		UClass* Class = ResolveClass(Arg);
		if (!Class)
		{
			OutError = FString::Printf(TEXT("Class '%s' not found (for Blueprint classes pass the /Game/... path)"), *Arg);
			return false;
		}
		if (Kind == TEXT("class"))           Out.PinCategory = UEdGraphSchema_K2::PC_Class;
		else if (Kind == TEXT("softobject")) Out.PinCategory = UEdGraphSchema_K2::PC_SoftObject;
		else if (Kind == TEXT("softclass"))  Out.PinCategory = UEdGraphSchema_K2::PC_SoftClass;
		else if (Kind == TEXT("interface"))  Out.PinCategory = UEdGraphSchema_K2::PC_Interface;
		else                                 Out.PinCategory = UEdGraphSchema_K2::PC_Object;
		Out.PinSubCategoryObject = Class;
		return true;
	}
	if (Kind == TEXT("struct"))
	{
		UScriptStruct* Struct = KnownStruct(Arg.ToLower());
		if (!Struct)
		{
			Struct = ResolveStruct(Arg);
		}
		if (!Struct)
		{
			OutError = FString::Printf(TEXT("Struct '%s' not found"), *Arg);
			return false;
		}
		Out.PinCategory = UEdGraphSchema_K2::PC_Struct;
		Out.PinSubCategoryObject = Struct;
		return true;
	}
	if (Kind == TEXT("enum"))
	{
		UEnum* Enum = ResolveEnum(Arg);
		if (!Enum)
		{
			OutError = FString::Printf(TEXT("Enum '%s' not found"), *Arg);
			return false;
		}
		Out.PinCategory = UEdGraphSchema_K2::PC_Byte;
		Out.PinSubCategoryObject = Enum;
		return true;
	}
	OutError = FString::Printf(TEXT("Unknown type prefix '%s:'"), *Kind);
	return false;
}

bool ParsePinType(const FString& InText, FEdGraphPinType& OutType, FString& OutError)
{
	OutType = FEdGraphPinType();
	FString Text = InText.TrimStartAndEnd();
	const FString Lower = Text.ToLower();
	if (Text.IsEmpty())
	{
		OutError = TEXT("type is empty");
		return false;
	}

	auto Inner = [&Text](int32 PrefixLen) { return Text.Mid(PrefixLen, Text.Len() - PrefixLen - 1).TrimStartAndEnd(); };

	if (Lower.EndsWith(TEXT("[]")))
	{
		if (!ParseTerminal(Text.LeftChop(2), OutType, OutError)) return false;
		OutType.ContainerType = EPinContainerType::Array;
		return true;
	}
	if (Lower.StartsWith(TEXT("array<")) && Lower.EndsWith(TEXT(">")))
	{
		if (!ParseTerminal(Inner(6), OutType, OutError)) return false;
		OutType.ContainerType = EPinContainerType::Array;
		return true;
	}
	if (Lower.StartsWith(TEXT("set<")) && Lower.EndsWith(TEXT(">")))
	{
		if (!ParseTerminal(Inner(4), OutType, OutError)) return false;
		OutType.ContainerType = EPinContainerType::Set;
		return true;
	}
	if (Lower.StartsWith(TEXT("map<")) && Lower.EndsWith(TEXT(">")))
	{
		FString KeyText, ValueText;
		if (!Inner(4).Split(TEXT(","), &KeyText, &ValueText))
		{
			OutError = TEXT("map type must look like map<KeyType,ValueType>");
			return false;
		}
		FEdGraphPinType ValueType;
		if (!ParseTerminal(KeyText, OutType, OutError) || !ParseTerminal(ValueText, ValueType, OutError)) return false;
		OutType.ContainerType = EPinContainerType::Map;
		OutType.PinValueType = FEdGraphTerminalType::FromPinType(ValueType);
		return true;
	}
	return ParseTerminal(Text, OutType, OutError);
}

static FString TerminalToString(const FName& Category, const FName& SubCategory, const UObject* SubObject)
{
	if (Category == UEdGraphSchema_K2::PC_Boolean) return TEXT("bool");
	if (Category == UEdGraphSchema_K2::PC_Int)     return TEXT("int");
	if (Category == UEdGraphSchema_K2::PC_Int64)   return TEXT("int64");
#if PIXIE_UE_AT_LEAST(5, 0)
	if (Category == UEdGraphSchema_K2::PC_Real)    return SubCategory == UEdGraphSchema_K2::PC_Double ? TEXT("double") : TEXT("float");
	if (Category == UEdGraphSchema_K2::PC_Double)  return TEXT("double");
#endif
	if (Category == UEdGraphSchema_K2::PC_Float)   return TEXT("float");
	if (Category == UEdGraphSchema_K2::PC_Name)    return TEXT("name");
	if (Category == UEdGraphSchema_K2::PC_String)  return TEXT("string");
	if (Category == UEdGraphSchema_K2::PC_Text)    return TEXT("text");
	if (Category == UEdGraphSchema_K2::PC_Exec)    return TEXT("exec");
	if (Category == UEdGraphSchema_K2::PC_Wildcard) return TEXT("wildcard");
	if (Category == UEdGraphSchema_K2::PC_Delegate) return TEXT("delegate");
	if (Category == UEdGraphSchema_K2::PC_MCDelegate) return TEXT("dispatcher");
	if (Category == UEdGraphSchema_K2::PC_Byte || Category == UEdGraphSchema_K2::PC_Enum)
	{
		return SubObject ? FString::Printf(TEXT("enum:%s"), *SubObject->GetName()) : FString(TEXT("byte"));
	}
	if (Category == UEdGraphSchema_K2::PC_Struct)
	{
		if (SubObject == TBaseStructure<FVector>::Get())      return TEXT("vector");
		if (SubObject == TBaseStructure<FVector2D>::Get())    return TEXT("vector2d");
		if (SubObject == TBaseStructure<FRotator>::Get())     return TEXT("rotator");
		if (SubObject == TBaseStructure<FTransform>::Get())   return TEXT("transform");
		if (SubObject == TBaseStructure<FLinearColor>::Get()) return TEXT("linearcolor");
		if (SubObject == TBaseStructure<FColor>::Get())       return TEXT("color");
		return FString::Printf(TEXT("struct:%s"), SubObject ? *SubObject->GetName() : TEXT("?"));
	}
	FString Prefix;
	if (Category == UEdGraphSchema_K2::PC_Object)          Prefix = TEXT("object");
	else if (Category == UEdGraphSchema_K2::PC_Class)      Prefix = TEXT("class");
	else if (Category == UEdGraphSchema_K2::PC_SoftObject) Prefix = TEXT("softobject");
	else if (Category == UEdGraphSchema_K2::PC_SoftClass)  Prefix = TEXT("softclass");
	else if (Category == UEdGraphSchema_K2::PC_Interface)  Prefix = TEXT("interface");
	if (!Prefix.IsEmpty())
	{
		if (SubCategory == UEdGraphSchema_K2::PSC_Self)
		{
			return Prefix + TEXT(":self");
		}
		return FString::Printf(TEXT("%s:%s"), *Prefix, SubObject ? *SubObject->GetName() : TEXT("?"));
	}
	return Category.ToString();
}

FString PinTypeToString(const FEdGraphPinType& Type)
{
	const FString Key = TerminalToString(Type.PinCategory, Type.PinSubCategory, Type.PinSubCategoryObject.Get());
	if (Type.IsArray()) return FString::Printf(TEXT("array<%s>"), *Key);
	if (Type.IsSet())   return FString::Printf(TEXT("set<%s>"), *Key);
	if (Type.IsMap())
	{
		const FString Value = TerminalToString(Type.PinValueType.TerminalCategory, Type.PinValueType.TerminalSubCategory,
			Type.PinValueType.TerminalSubCategoryObject.Get());
		return FString::Printf(TEXT("map<%s,%s>"), *Key, *Value);
	}
	return Key;
}

static FString TerminalJsonToText(const TSharedPtr<FJsonValue>& Value, const FName& Category, const UObject* SubObject)
{
	if (!Value.IsValid())
	{
		return FString();
	}
	if (Category == UEdGraphSchema_K2::PC_Struct && Value->Type == EJson::Array)
	{
		const TArray<TSharedPtr<FJsonValue>>& A = Value->AsArray();
		auto N = [&A](int32 I) { return A.IsValidIndex(I) ? NumberToString(A[I]->AsNumber()) : FString(TEXT("0")); };
		if (SubObject == TBaseStructure<FVector>::Get())      return FString::Printf(TEXT("(X=%s,Y=%s,Z=%s)"), *N(0), *N(1), *N(2));
		if (SubObject == TBaseStructure<FVector2D>::Get())    return FString::Printf(TEXT("(X=%s,Y=%s)"), *N(0), *N(1));
		if (SubObject == TBaseStructure<FRotator>::Get())     return FString::Printf(TEXT("(Pitch=%s,Yaw=%s,Roll=%s)"), *N(0), *N(1), *N(2));
		if (SubObject == TBaseStructure<FLinearColor>::Get()) return FString::Printf(TEXT("(R=%s,G=%s,B=%s,A=%s)"), *N(0), *N(1), *N(2), A.Num() > 3 ? *N(3) : TEXT("1"));
		if (SubObject == TBaseStructure<FColor>::Get())       return FString::Printf(TEXT("(R=%s,G=%s,B=%s,A=%s)"), *N(0), *N(1), *N(2), A.Num() > 3 ? *N(3) : TEXT("255"));
	}
	if (Value->Type == EJson::Boolean)
	{
		return Value->AsBool() ? TEXT("True") : TEXT("False");
	}
	return JsonValueToString(Value);
}

FString JsonToPropertyText(const TSharedPtr<FJsonValue>& Value, const FEdGraphPinType& Type)
{
	const UObject* SubObject = Type.PinSubCategoryObject.Get();
	if ((Type.IsArray() || Type.IsSet()) && Value.IsValid() && Value->Type == EJson::Array)
	{
		TArray<FString> Items;
		for (const TSharedPtr<FJsonValue>& Item : Value->AsArray())
		{
			FString ItemText = TerminalJsonToText(Item, Type.PinCategory, SubObject);
			if (Item->Type == EJson::String &&
				(Type.PinCategory == UEdGraphSchema_K2::PC_String || Type.PinCategory == UEdGraphSchema_K2::PC_Name ||
				 Type.PinCategory == UEdGraphSchema_K2::PC_Text))
			{
				ItemText = FString::Printf(TEXT("\"%s\""), *ItemText.ReplaceCharWithEscapedChar());
			}
			Items.Add(ItemText);
		}
		return FString::Printf(TEXT("(%s)"), *FString::Join(Items, TEXT(",")));
	}
	return TerminalJsonToText(Value, Type.PinCategory, SubObject);
}

// =====================================================================================
// Graphs / nodes / pins
// =====================================================================================

const UEdGraphSchema_K2* K2()
{
	return GetDefault<UEdGraphSchema_K2>();
}

FName UniqueKismetName(UBlueprint* Blueprint, const FString& Name)
{
#if PIXIE_UE_AT_LEAST(5, 1)
	return FBlueprintEditorUtils::FindUniqueKismetName(Blueprint, Name);
#else
	// UE 5.0's FindUniqueKismetName starts KismetName empty and always formats "<Name>_0" (5.1 fixed it).
	// Validate the desired name first and add the suffix only when it is really taken.
	if (!Blueprint) return FName(*Name);
	FKismetNameValidator Validator(Blueprint);
	FName Candidate(*Name);
	for (int32 Count = 0; Validator.IsValid(Candidate) != EValidatorResult::Ok && Count < 1000; ++Count)
	{
		Candidate = FName(*FString::Printf(TEXT("%s_%d"), *Name, Count));
	}
	return Candidate;
#endif
}

TArray<UEdGraph*> GetAllGraphs(UBlueprint* Blueprint)
{
	TArray<UEdGraph*> Graphs;
	if (!Blueprint)
	{
		return Graphs;
	}
	Graphs.Append(Blueprint->UbergraphPages);
	Graphs.Append(Blueprint->FunctionGraphs);
	Graphs.Append(Blueprint->MacroGraphs);
	Graphs.Append(Blueprint->DelegateSignatureGraphs);
	Graphs.RemoveAll([](const UEdGraph* G) { return G == nullptr; });
	return Graphs;
}

TArray<FString> GraphNames(UBlueprint* Blueprint)
{
	TArray<FString> Names;
	for (UEdGraph* Graph : GetAllGraphs(Blueprint))
	{
		Names.Add(Graph->GetName());
	}
	return Names;
}

UEdGraph* FindGraph(UBlueprint* Blueprint, const FString& InName)
{
	if (!Blueprint)
	{
		return nullptr;
	}
	const FString Name = Normalize(InName);
	if (Name.IsEmpty() || Name == TEXT("event") || Name == TEXT("eventgraph") || Name == TEXT("ubergraph"))
	{
		for (UEdGraph* Graph : Blueprint->UbergraphPages)
		{
			if (Graph && Normalize(Graph->GetName()) == TEXT("eventgraph")) return Graph;
		}
		return Blueprint->UbergraphPages.Num() > 0 ? Blueprint->UbergraphPages[0] : nullptr;
	}
	const FString Alias = (Name == TEXT("constructionscript") || Name == TEXT("construction")) ? TEXT("userconstructionscript") : Name;
	for (UEdGraph* Graph : GetAllGraphs(Blueprint))
	{
		if (Normalize(Graph->GetName()) == Alias)
		{
			return Graph;
		}
	}
	return nullptr;
}

FString GraphKind(UBlueprint* Blueprint, UEdGraph* Graph)
{
	if (!Blueprint || !Graph)                               return TEXT("unknown");
	if (Blueprint->UbergraphPages.Contains(Graph))          return TEXT("event_graph");
	if (Blueprint->FunctionGraphs.Contains(Graph))          return TEXT("function");
	if (Blueprint->MacroGraphs.Contains(Graph))             return TEXT("macro");
	if (Blueprint->DelegateSignatureGraphs.Contains(Graph)) return TEXT("dispatcher");
	return TEXT("other");
}

FString NodeId(const UEdGraphNode* Node)
{
	return Node ? Node->NodeGuid.ToString(EGuidFormats::Digits).Left(8).ToLower() : FString();
}

FString NodeTitle(const UEdGraphNode* Node)
{
	if (!Node)
	{
		return FString();
	}
	FString Title = Node->GetNodeTitle(ENodeTitleType::ListView).ToString();
	Title.ReplaceInline(TEXT("\n"), TEXT(" "));
	return Title;
}

FString NodeKind(const UEdGraphNode* Node)
{
	if (!Node)
	{
		return FString();
	}
	FString Kind = Node->GetClass()->GetName();
	Kind.RemoveFromStart(TEXT("K2Node_"));
	Kind.RemoveFromStart(TEXT("EdGraphNode_"));
	return Kind;
}

UEdGraphNode* FindNodeById(UEdGraph* Graph, const FString& InId, FString& OutError)
{
	const FString Id = InId.TrimStartAndEnd().ToLower();
	if (!Graph)
	{
		OutError = TEXT("graph not found");
		return nullptr;
	}
	if (Id.Len() < 4)
	{
		OutError = FString::Printf(TEXT("node id '%s' is too short: use the 8-char id from ue_bp_graph_read"), *InId);
		return nullptr;
	}
	TArray<UEdGraphNode*> Matches;
	for (UEdGraphNode* Node : Graph->Nodes)
	{
		if (Node && Node->NodeGuid.ToString(EGuidFormats::Digits).ToLower().StartsWith(Id))
		{
			Matches.Add(Node);
		}
	}
	if (Matches.Num() == 1)
	{
		return Matches[0];
	}
	OutError = Matches.Num() == 0
		? FString::Printf(TEXT("node '%s' not found in graph '%s' (read the graph again: ids change only when nodes are recreated)"), *InId, *Graph->GetName())
		: FString::Printf(TEXT("node id '%s' is ambiguous in graph '%s'"), *InId, *Graph->GetName());
	return nullptr;
}

FString PinLabel(const UEdGraphPin* Pin)
{
	return Pin ? Pin->GetDisplayName().ToString() : FString();
}

static bool IsExec(const UEdGraphPin* Pin)
{
	return Pin && Pin->PinType.PinCategory == UEdGraphSchema_K2::PC_Exec;
}

UEdGraphPin* FindPin(UEdGraphNode* Node, const FString& InName, EEdGraphPinDirection PreferredDirection)
{
	if (!Node)
	{
		return nullptr;
	}
	const FString Name = Normalize(InName);
	TArray<UEdGraphPin*> Visible;
	for (UEdGraphPin* Pin : Node->Pins)
	{
		if (Pin && !Pin->bHidden)
		{
			Visible.Add(Pin);
		}
	}

	auto Pick = [&Visible, PreferredDirection](TFunctionRef<bool(const UEdGraphPin*)> Pred) -> UEdGraphPin*
	{
		UEdGraphPin* Fallback = nullptr;
		for (UEdGraphPin* Pin : Visible)
		{
			if (!Pred(Pin)) continue;
			if (PreferredDirection == EGPD_MAX || Pin->Direction == PreferredDirection) return Pin;
			if (!Fallback) Fallback = Pin;
		}
		return Fallback;
	};

	if (UEdGraphPin* Pin = Pick([&Name](const UEdGraphPin* P) { return Normalize(P->PinName.ToString()) == Name; })) return Pin;
	if (UEdGraphPin* Pin = Pick([&Name](const UEdGraphPin* P) { return Normalize(PinLabel(P)) == Name; }))         return Pin;

	auto FirstExec = [&Visible](EEdGraphPinDirection Dir) -> UEdGraphPin*
	{
		for (UEdGraphPin* Pin : Visible)
		{
			if (IsExec(Pin) && Pin->Direction == Dir) return Pin;
		}
		return nullptr;
	};
	if (Name == TEXT("exec") || Name == TEXT("in") || Name == TEXT("execute") || Name == TEXT("execin"))
	{
		return FirstExec(EGPD_Input);
	}
	if (Name == TEXT("then") || Name == TEXT("out") || Name == TEXT("execout") || Name == TEXT("next"))
	{
		return FirstExec(EGPD_Output);
	}
	// "ReturnValue" is the usual name of a function result pin (and what Pixie 5.1+ calls it); some older engines name
	// a node's single output differently (Make Vector on 5.0: "Vector"), so treat it as an output-pin alias too.
	if (Name == TEXT("return") || Name == TEXT("result") || Name == TEXT("output") || Name == TEXT("value") ||
	    Name == TEXT("returnvalue"))
	{
		for (UEdGraphPin* Pin : Visible)
		{
			if (!IsExec(Pin) && Pin->Direction == EGPD_Output) return Pin;
		}
	}
	if (Name == TEXT("target") || Name == TEXT("self"))
	{
		return Pick([](const UEdGraphPin* P) { return P->PinName == UEdGraphSchema_K2::PN_Self; });
	}
	return nullptr;
}

TArray<FString> PinNames(const UEdGraphNode* Node)
{
	TArray<FString> Names;
	if (!Node)
	{
		return Names;
	}
	for (const UEdGraphPin* Pin : Node->Pins)
	{
		if (Pin && !Pin->bHidden)
		{
			Names.Add(FString::Printf(TEXT("%s %s (%s)"), Pin->Direction == EGPD_Input ? TEXT("in") : TEXT("out"),
				*Pin->PinName.ToString(), *PinTypeToString(Pin->PinType)));
		}
	}
	return Names;
}

FPixieJson PinToJson(const UEdGraphPin* Pin)
{
	FPixieJson Obj = MakeShared<FJsonObject>();
	Obj->SetStringField(TEXT("n"), Pin->PinName.ToString());
	Obj->SetStringField(TEXT("d"), Pin->Direction == EGPD_Input ? TEXT("in") : TEXT("out"));
	Obj->SetStringField(TEXT("t"), PinTypeToString(Pin->PinType));
	const FString Label = PinLabel(Pin);
	if (!Label.IsEmpty() && Normalize(Label) != Normalize(Pin->PinName.ToString()))
	{
		Obj->SetStringField(TEXT("label"), Label);
	}
	if (Pin->Direction == EGPD_Input && Pin->LinkedTo.Num() == 0 && !IsExec(Pin))
	{
		const FString Default = Pin->GetDefaultAsString();
		if (!Default.IsEmpty())
		{
			Obj->SetStringField(TEXT("v"), Default);
		}
	}
	if (Pin->LinkedTo.Num() > 0)
	{
		TArray<FString> Links;
		for (const UEdGraphPin* Other : Pin->LinkedTo)
		{
			if (Other && Other->GetOwningNodeUnchecked())
			{
				Links.Add(NodeId(Other->GetOwningNode()) + TEXT(".") + Other->PinName.ToString());
			}
		}
		SetStrings(Obj, TEXT("to"), Links);
	}
	return Obj;
}

FPixieJson NodeToJson(const UEdGraphNode* Node)
{
	FPixieJson Obj = MakeShared<FJsonObject>();
	Obj->SetStringField(TEXT("id"), NodeId(Node));
	Obj->SetStringField(TEXT("title"), NodeTitle(Node));
	Obj->SetStringField(TEXT("kind"), NodeKind(Node));
	// Language-neutral identity: titles follow the editor language ("Событие BeginPlay"), these never do.
	if (const UK2Node_CallFunction* Call = Cast<UK2Node_CallFunction>(Node))
	{
		if (const UFunction* Function = Call->GetTargetFunction())
		{
			Obj->SetStringField(TEXT("function"), FString::Printf(TEXT("%s.%s"), *Function->GetOwnerClass()->GetName(), *Function->GetName()));
		}
	}
	else if (const UK2Node_ComponentBoundEvent* Bound = Cast<UK2Node_ComponentBoundEvent>(Node))
	{
		Obj->SetStringField(TEXT("component"), Bound->ComponentPropertyName.ToString());
		Obj->SetStringField(TEXT("event"), Bound->DelegatePropertyName.ToString());
	}
	else if (const UK2Node_CustomEvent* Custom = Cast<UK2Node_CustomEvent>(Node))
	{
		Obj->SetStringField(TEXT("event"), Custom->CustomFunctionName.ToString());
	}
	else if (const UK2Node_Event* Event = Cast<UK2Node_Event>(Node))
	{
		Obj->SetStringField(TEXT("event"), Event->EventReference.GetMemberName().ToString());
	}
	else if (const UK2Node_Variable* Variable = Cast<UK2Node_Variable>(Node))
	{
		Obj->SetStringField(TEXT("variable"), Variable->GetVarNameString());
	}
	else if (const UK2Node_MacroInstance* Macro = Cast<UK2Node_MacroInstance>(Node))
	{
		if (const UEdGraph* MacroGraph = Macro->GetMacroGraph()) Obj->SetStringField(TEXT("macro"), MacroGraph->GetName());
	}
	TArray<TSharedPtr<FJsonValue>> Pos;
	Pos.Add(MakeShared<FJsonValueNumber>(Node->NodePosX));
	Pos.Add(MakeShared<FJsonValueNumber>(Node->NodePosY));
	Obj->SetArrayField(TEXT("pos"), Pos);
	if (!Node->IsNodeEnabled())
	{
		Obj->SetBoolField(TEXT("disabled"), true);
	}
	if (!Node->NodeComment.IsEmpty())
	{
		Obj->SetStringField(TEXT("comment"), Node->NodeComment);
	}
	TArray<TSharedPtr<FJsonValue>> Pins;
	for (const UEdGraphPin* Pin : Node->Pins)
	{
		if (Pin && !Pin->bHidden)
		{
			Pins.Add(MakeShared<FJsonValueObject>(PinToJson(Pin)));
		}
	}
	Obj->SetArrayField(TEXT("pins"), Pins);
	return Obj;
}


// =====================================================================================
// Atomic edits
// =====================================================================================

FAtomicEdit::FAtomicEdit(const FText& Title, bool bForcePrivate)
{
	if (GIsTransacting)
	{
		return; // an undo/redo is being applied right now: never record on top of it
	}
	// Only the outermost transaction can be reverted safely: GUndo->Apply() reverts the WHOLE open transaction.
	if (!bForcePrivate && GEditor && GEditor->CanTransact() && GUndo == nullptr)
	{
		Scoped = MakeUnique<FScopedTransaction>(Title);
		if (!Scoped->IsOutstanding())
		{
			Scoped.Reset();
		}
	}
	if (!Scoped)
	{
		Private = MakeUnique<FTransaction>(TEXT("PixieBridge"), Title, false);
		PreviousUndo = GUndo;
		GUndo = Private.Get();
		Private->BeginOperation();
	}
}

FAtomicEdit::~FAtomicEdit()
{
	if (!bFinished)
	{
		Commit();
	}
}

void FAtomicEdit::Commit()
{
	if (bFinished) return;
	bFinished = true;
	if (Private)
	{
		Private->Finalize();
		Private->EndOperation();
		GUndo = PreviousUndo;
	}
	Scoped.Reset(); // ends the editor transaction: one undo step
}

bool FAtomicEdit::Rollback(FString& OutProblem)
{
	if (bFinished)
	{
		OutProblem = TEXT("edit already finished");
		return false;
	}
	bFinished = true;
	ITransaction* Recording = Scoped ? GUndo : static_cast<ITransaction*>(Private.Get());
	if (!Recording)
	{
		OutProblem = TEXT("changes were not being recorded (the editor was applying an undo)");
		Scoped.Reset();
		return false;
	}
	const bool bWasTransacting = GIsTransacting;
	GIsTransacting = true; // PostEditUndo handlers must not record new changes into the transaction we revert
	Recording->Apply();
	GIsTransacting = bWasTransacting;
	if (Private)
	{
		Private->EndOperation();
		GUndo = PreviousUndo;
	}
	if (Scoped)
	{
		Scoped->Cancel(); // nothing goes to the undo history
		Scoped.Reset();
	}
	return true;
}

void FAtomicEdit::Discard()
{
	if (bFinished) return;
	bFinished = true;
	if (Private)
	{
		Private->EndOperation();
		GUndo = PreviousUndo;
	}
	if (Scoped)
	{
		Scoped->Cancel();
		Scoped.Reset();
	}
}

FPixieJson FAtomicEdit::Fail(const FPixieJson& Error)
{
	FString Problem;
	const bool bReverted = Rollback(Problem);
	if (Error.IsValid() && bReverted)
	{
		Error->SetStringField(TEXT("error"), Error->GetStringField(TEXT("error")) + TEXT(" (nothing was changed)"));
	}
	return Error;
}

bool ValidateScalarText(const FEdGraphPinType& Type, const FString& InText, FString& OutError)
{
	if (Type.IsContainer() || Type.PinSubCategoryObject.IsValid())
	{
		return true; // enums, structs, objects are validated elsewhere
	}
	const FString Text = InText.TrimStartAndEnd();
	const FName Cat = Type.PinCategory;
	auto IsInteger = [](const FString& S)
	{
		int32 Start = (S.StartsWith(TEXT("-")) || S.StartsWith(TEXT("+"))) ? 1 : 0;
		if (S.Len() <= Start) return false;
		for (int32 I = Start; I < S.Len(); ++I)
		{
			if (!FChar::IsDigit(S[I])) return false;
		}
		return true;
	};
	bool bOk = true;
	const TCHAR* Expected = TEXT("");
	if (Cat == UEdGraphSchema_K2::PC_Int || Cat == UEdGraphSchema_K2::PC_Int64 || Cat == UEdGraphSchema_K2::PC_Byte)
	{
		bOk = IsInteger(Text);
		Expected = TEXT("a whole number, e.g. 3");
	}
#if PIXIE_UE_AT_LEAST(5, 0)
	else if (Cat == UEdGraphSchema_K2::PC_Real || Cat == UEdGraphSchema_K2::PC_Float || Cat == UEdGraphSchema_K2::PC_Double)
#else
	else if (Cat == UEdGraphSchema_K2::PC_Float)
#endif
	{
		bOk = Text.IsNumeric();
		Expected = TEXT("a number, e.g. 2.5");
	}
	else if (Cat == UEdGraphSchema_K2::PC_Boolean)
	{
		const FString L = Text.ToLower();
		bOk = L == TEXT("true") || L == TEXT("false") || L == TEXT("1") || L == TEXT("0");
		Expected = TEXT("true or false");
	}
	if (!bOk)
	{
		OutError = FString::Printf(TEXT("'%s' is not valid for %s: expected %s"), *InText, *PinTypeToString(Type), Expected);
	}
	return bOk;
}

} // namespace Pixie
