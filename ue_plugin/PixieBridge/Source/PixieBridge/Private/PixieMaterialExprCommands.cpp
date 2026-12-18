// Input pin names of a material expression for UE 5.0-5.2.
//
// MaterialEditingLibrary.get_material_expression_input_names exists only from UE 5.3 on. In 5.0-5.2 the names
// still come from UMaterialExpression::GetInputName (the same call the engine's own MaterialEditingLibrary uses);
// this command exposes them to Pixie's material tools without a Python API that does not exist there.

#include "PixieCommands.h"

#include "Materials/Material.h"
#include "Materials/MaterialExpression.h"
#if !PIXIE_UE_AT_LEAST(5, 3)
#include "MaterialGraph/MaterialGraphNode.h"
#include "Materials/MaterialExpressionMaterialFunctionCall.h"
#endif

using namespace Pixie;

FPixieJson PixieCmd::MaterialExpr(const FPixieJson& Req)
{
#if PIXIE_UE_AT_LEAST(5, 3)
	return ErrorJson(TEXT("materialexpr is only needed before UE 5.3; use MaterialEditingLibrary.get_material_expression_input_names"));
#else
	const FString ExprPath = GetStr(Req, TEXT("expression"));
	UMaterialExpression* Expr = ExprPath.IsEmpty() ? nullptr : FindObject<UMaterialExpression>(nullptr, *ExprPath);
	if (!Expr)
	{
		if (UMaterial* Material = Cast<UMaterial>(ResolveAssetObject(GetStr(Req, TEXT("material")))))
		{
			const FString ExprName = GetStr(Req, TEXT("name"));
			if (!ExprName.IsEmpty()) Expr = FindObject<UMaterialExpression>(Material, *ExprName);
		}
	}
	if (!Expr)
	{
		return ErrorJson(FString::Printf(TEXT("material expression not found: %s"), *ExprPath));
	}
	TArray<FString> Names;
	const TArray<FExpressionInput*> Inputs = Expr->GetInputs();
	if (UMaterialExpressionMaterialFunctionCall* FunctionCall = Cast<UMaterialExpressionMaterialFunctionCall>(Expr))
	{
		for (int32 Index = 0; Index < Inputs.Num(); ++Index)
		{
			Names.Add(FunctionCall->GetInputNameWithType(Index, false).ToString());
		}
	}
	else
	{
		for (int32 Index = 0; Index < Inputs.Num(); ++Index)
		{
			Names.Add(UMaterialGraphNode::GetShortenPinName(Expr->GetInputName(Index)).ToString());
		}
	}
	FPixieJson Result = MakeOk();
	SetStrings(Result, TEXT("inputs"), Names);
	return Result;
#endif
}
