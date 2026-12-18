#pragma once

#include "PixieCommon.h"

class UBlueprint;

/** Every command takes the parsed request and returns {"ok":true,...} or Pixie::ErrorJson(...). */
namespace PixieCmd
{
	// PixieBlueprintCommands.cpp
	FPixieJson Describe(const FPixieJson& Req);
	FPixieJson Variables(const FPixieJson& Req);

	// PixieComponentCommands.cpp
	FPixieJson Components(const FPixieJson& Req);

	// PixieInputCommands.cpp
	FPixieJson Input(const FPixieJson& Req);

	// PixieMaterialExprCommands.cpp
	FPixieJson MaterialExpr(const FPixieJson& Req);
	FPixieJson Functions(const FPixieJson& Req);
	FPixieJson Interfaces(const FPixieJson& Req);
	FPixieJson Compile(const FPixieJson& Req);

	// PixieGraphCommands.cpp
	FPixieJson ReadGraph(const FPixieJson& Req);
	FPixieJson FindNodes(const FPixieJson& Req);
	FPixieJson EditGraph(const FPixieJson& Req);

	// PixieEditorCommands.cpp
	FPixieJson UndoRedo(const FPixieJson& Req, bool bRedo);
	FPixieJson History(const FPixieJson& Req);
	FPixieJson RevertOpen(const FPixieJson& Req);

	// PixieBrushCommands.cpp
	FPixieJson BrushAdd(const FPixieJson& Req);

	/** Compiles and returns {"status","errors":[],"warnings":[]}; never saves the package. */
	FPixieJson CompileAndCollect(UBlueprint* Blueprint);
}
