#include "PixieBlueprintLibrary.h"

#include "PixieCommands.h"

namespace
{
const TCHAR* const Commands[] = {
	TEXT("info"), TEXT("describe"), TEXT("read_graph"), TEXT("find_nodes"), TEXT("edit_graph"),
	TEXT("variables"), TEXT("components"), TEXT("functions"), TEXT("interfaces"), TEXT("compile"),
	TEXT("undo"), TEXT("redo"), TEXT("history"), TEXT("revert_open"), TEXT("brush_add"),
	TEXT("input"), TEXT("material_expr"),
};

FPixieJson Info()
{
	FPixieJson Result = Pixie::MakeOk();
	Result->SetStringField(TEXT("plugin"), TEXT("PixieBridge"));
	Result->SetNumberField(TEXT("api"), Pixie::ApiVersion);
	Result->SetStringField(TEXT("engine"), FString::Printf(TEXT("%d.%d.%d"), ENGINE_MAJOR_VERSION, ENGINE_MINOR_VERSION, ENGINE_PATCH_VERSION));
	TArray<FString> Names;
	for (const TCHAR* Name : Commands)
	{
		Names.Add(Name);
	}
	Pixie::SetStrings(Result, TEXT("commands"), Names);
	return Result;
}
} // namespace

FString UPixieBlueprintLibrary::GetApiInfo()
{
	return Pixie::ToJsonString(Info());
}

FString UPixieBlueprintLibrary::Execute(const FString& RequestJson)
{
	const FPixieJson Req = Pixie::ParseJson(RequestJson);
	if (!Req.IsValid())
	{
		return Pixie::ToJsonString(Pixie::ErrorJson(TEXT("request is not valid JSON")));
	}
	const FString Cmd = Pixie::Normalize(Pixie::GetStr(Req, TEXT("cmd")));

	FPixieJson Result;
	if (Cmd == TEXT("info"))                 Result = Info();
	else if (Cmd == TEXT("describe"))        Result = PixieCmd::Describe(Req);
	else if (Cmd == TEXT("readgraph"))       Result = PixieCmd::ReadGraph(Req);
	else if (Cmd == TEXT("findnodes"))       Result = PixieCmd::FindNodes(Req);
	else if (Cmd == TEXT("editgraph"))       Result = PixieCmd::EditGraph(Req);
	else if (Cmd == TEXT("variables"))       Result = PixieCmd::Variables(Req);
	else if (Cmd == TEXT("components"))      Result = PixieCmd::Components(Req);
	else if (Cmd == TEXT("input"))           Result = PixieCmd::Input(Req);
	else if (Cmd == TEXT("materialexpr"))    Result = PixieCmd::MaterialExpr(Req);
	else if (Cmd == TEXT("functions"))       Result = PixieCmd::Functions(Req);
	else if (Cmd == TEXT("interfaces"))      Result = PixieCmd::Interfaces(Req);
	else if (Cmd == TEXT("compile"))         Result = PixieCmd::Compile(Req);
	else if (Cmd == TEXT("undo"))            Result = PixieCmd::UndoRedo(Req, false);
	else if (Cmd == TEXT("redo"))            Result = PixieCmd::UndoRedo(Req, true);
	else if (Cmd == TEXT("history"))         Result = PixieCmd::History(Req);
	else if (Cmd == TEXT("revertopen"))      Result = PixieCmd::RevertOpen(Req);
	else if (Cmd == TEXT("brushadd"))        Result = PixieCmd::BrushAdd(Req);
	else
	{
		TArray<FString> Names;
		for (const TCHAR* Name : Commands) Names.Add(Name);
		Result = Pixie::ErrorJson(FString::Printf(TEXT("unknown cmd '%s'"), *Pixie::GetStr(Req, TEXT("cmd"))), Names);
	}
	return Pixie::ToJsonString(Result);
}
