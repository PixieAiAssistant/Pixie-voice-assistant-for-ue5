// BSP geometry ("Geometry" tab of Place Actors): box, cone, cylinder, sphere, stairs.
//
// The stock Python API can spawn an empty ABrush, but cannot run a brush builder (UBrushBuilder::Build
// is not exposed), so a Python-spawned brush has no shape. This command does what the editor does when
// a shape is dragged from the Geometry tab: configure the builder, build it into the builder brush,
// then "BRUSH ADD" / "BRUSH SUBTRACT" clones it into a real brush actor and rebuilds BSP.

#include "PixieCommands.h"

#include "Editor.h"
#include "Engine/Brush.h"
#include "Engine/BrushBuilder.h"
#include "Engine/World.h"
#include "EngineUtils.h"
#include "ScopedTransaction.h"

#define LOCTEXT_NAMESPACE "PixieBridge"

using namespace Pixie;

namespace
{
struct FShape
{
	const TCHAR* Name;
	const TCHAR* Builder;
};

const FShape Shapes[] = {
	{TEXT("box"), TEXT("CubeBuilder")},
	{TEXT("cube"), TEXT("CubeBuilder")},
	{TEXT("cone"), TEXT("ConeBuilder")},
	{TEXT("cylinder"), TEXT("CylinderBuilder")},
	{TEXT("sphere"), TEXT("TetrahedronBuilder")},
	{TEXT("linear_stairs"), TEXT("LinearStairBuilder")},
	{TEXT("curved_stairs"), TEXT("CurvedStairBuilder")},
	{TEXT("spiral_stairs"), TEXT("SpiralStairBuilder")},
	{TEXT("sheet"), TEXT("SheetBuilder")},
};

FVector ReadVector(const FPixieJson& Req, const TCHAR* Key, const FVector& Default)
{
	const TArray<TSharedPtr<FJsonValue>>* Items = nullptr;
	if (Req->TryGetArrayField(Key, Items) && Items->Num() >= 3)
	{
		return FVector((*Items)[0]->AsNumber(), (*Items)[1]->AsNumber(), (*Items)[2]->AsNumber());
	}
	return Default;
}

TArray<FString> BuilderProperties(UClass* Class)
{
	TArray<FString> Names;
	for (TFieldIterator<FProperty> It(Class); It; ++It)
	{
		if (It->HasAnyPropertyFlags(CPF_Edit) && It->GetOwnerClass() != UBrushBuilder::StaticClass()
			&& It->GetOwnerClass() != UObject::StaticClass())
		{
			Names.Add(It->GetName());
		}
	}
	return Names;
}
} // namespace

FPixieJson PixieCmd::BrushAdd(const FPixieJson& Req)
{
	if (!GEditor)
	{
		return ErrorJson(TEXT("the editor is not available"));
	}
	UWorld* World = GEditor->GetEditorWorldContext().World();
	if (!World || !World->GetDefaultBrush())
	{
		return ErrorJson(TEXT("no editor level is open"));
	}

	const FString ShapeName = Normalize(GetStr(Req, TEXT("shape"), TEXT("box")));
	const TCHAR* BuilderName = nullptr;
	TArray<FString> Known;
	for (const FShape& Shape : Shapes)
	{
		Known.Add(Shape.Name);
		if (Normalize(Shape.Name) == ShapeName)
		{
			BuilderName = Shape.Builder;
		}
	}
	if (!BuilderName)
	{
		return ErrorJson(FString::Printf(TEXT("unknown brush shape '%s'"), *GetStr(Req, TEXT("shape"))), Known);
	}
	UClass* BuilderClass = FindObject<UClass>(nullptr, *FString::Printf(TEXT("/Script/UnrealEd.%s"), BuilderName));
	if (!BuilderClass)
	{
		BuilderClass = LoadObject<UClass>(nullptr, *FString::Printf(TEXT("/Script/UnrealEd.%s"), BuilderName));
	}
	if (!BuilderClass)
	{
		return ErrorJson(FString::Printf(TEXT("brush builder %s is not available"), BuilderName));
	}

	UBrushBuilder* Builder = NewObject<UBrushBuilder>(GetTransientPackage(), BuilderClass);
	// Builder settings by the names shown in the editor ("Z", "OuterRadius", "Sides", "NumSteps", ...).
	const TSharedPtr<FJsonObject>* Params = nullptr;
	if (Req->TryGetObjectField(TEXT("params"), Params))
	{
		const TArray<FString> Names = BuilderProperties(BuilderClass);
		for (const TPair<FString, TSharedPtr<FJsonValue>>& Entry : (*Params)->Values)
		{
			FProperty* Found = nullptr;
			for (TFieldIterator<FProperty> It(BuilderClass); It; ++It)
			{
				if (Normalize(It->GetName()) == Normalize(Entry.Key))
				{
					Found = *It;
					break;
				}
			}
			if (!Found || !Names.Contains(Found->GetName()))
			{
				return ErrorJson(FString::Printf(TEXT("%s has no setting '%s'"), BuilderName, *Entry.Key), Names);
			}
			const FString Text = JsonValueToString(Entry.Value);
#if PIXIE_UE_AT_LEAST(5, 1)
			const TCHAR* Parsed = Found->ImportText_InContainer(*Text, Builder, Builder, PPF_None);
#else
			const TCHAR* Parsed = Found->ImportText(*Text, Found->ContainerPtrToValuePtr<uint8>(Builder), PPF_None, Builder);
#endif
			if (!Parsed)
			{
				return ErrorJson(FString::Printf(TEXT("bad value '%s' for %s"), *Text, *Found->GetName()));
			}
		}
	}

	const bool bSubtract = Normalize(GetStr(Req, TEXT("brush_type"), TEXT("additive"))).StartsWith(TEXT("sub"));
	const FVector Location = ReadVector(Req, TEXT("location"), FVector::ZeroVector);
	const FVector Rot = ReadVector(Req, TEXT("rotation"), FVector::ZeroVector); // pitch, yaw, roll

	TSet<ABrush*> Before;
	for (TActorIterator<ABrush> It(World); It; ++It)
	{
		Before.Add(*It);
	}

	FScopedTransaction Transaction(UndoTitle(Req, LOCTEXT("PixieBrushAdd", "Pixie: add BSP brush")));
	ABrush* BuilderBrush = World->GetDefaultBrush();
	BuilderBrush->Modify();
	if (!Builder->Build(World, BuilderBrush))
	{
		Transaction.Cancel();
		return ErrorJson(TEXT("the brush builder rejected these settings"), BuilderProperties(BuilderClass));
	}
	BuilderBrush->SetActorLocation(Location, false, nullptr, ETeleportType::TeleportPhysics);
	BuilderBrush->SetActorRotation(FRotator(Rot.X, Rot.Y, Rot.Z));
	GEditor->Exec(World, bSubtract ? TEXT("BRUSH SUBTRACT") : TEXT("BRUSH ADD"));

	ABrush* Created = nullptr;
	for (TActorIterator<ABrush> It(World); It; ++It)
	{
		if (!Before.Contains(*It) && *It != BuilderBrush)
		{
			Created = *It;
		}
	}
	if (!Created)
	{
		Transaction.Cancel();
		return ErrorJson(TEXT("the editor did not create the brush"));
	}
	const FString Label = GetStr(Req, TEXT("label"));
	if (!Label.IsEmpty())
	{
		Created->SetActorLabel(Label);
	}

	FPixieJson Result = MakeOk();
	Result->SetStringField(TEXT("name"), Created->GetName());
	Result->SetStringField(TEXT("label"), Created->GetActorLabel());
	Result->SetStringField(TEXT("shape"), GetStr(Req, TEXT("shape"), TEXT("box")));
	Result->SetStringField(TEXT("brush_type"), bSubtract ? TEXT("subtractive") : TEXT("additive"));
	const FVector Where = Created->GetActorLocation();
	TArray<TSharedPtr<FJsonValue>> Loc = {
		MakeShared<FJsonValueNumber>(Where.X), MakeShared<FJsonValueNumber>(Where.Y), MakeShared<FJsonValueNumber>(Where.Z)};
	Result->SetArrayField(TEXT("location"), Loc);
	SetStrings(Result, TEXT("settings"), BuilderProperties(BuilderClass));
	return Result;
}

#undef LOCTEXT_NAMESPACE
