#pragma once

#include "PixieCommon.h"

class UBlueprint;

/** Every command takes the parsed request and returns {"ok":true,...} or Pixie::MakeError(...). */
namespace PixieCmd
{
	// PixieBlueprintCommands.cpp
	FPixieJson Describe(const FPixieJson& Req);
	FPixieJson Variables(const FPixieJson& Req);
	FPixieJson Functions(const FPixieJson& Req);
	FPixieJson Interfaces(const FPixieJson& Req);
	FPixieJson Compile(const FPixieJson& Req);

	// PixieGraphCommands.cpp
	FPixieJson ReadGraph(const FPixieJson& Req);
	FPixieJson FindNodes(const FPixieJson& Req);
	FPixieJson EditGraph(const FPixieJson& Req);

	/** Compiles and returns {"status","errors":[],"warnings":[]}; never saves the package. */
	FPixieJson CompileAndCollect(UBlueprint* Blueprint);
}
