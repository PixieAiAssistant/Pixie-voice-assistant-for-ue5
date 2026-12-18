#pragma once

#include "CoreMinimal.h"
#include "Dom/JsonObject.h"
#include "Dom/JsonValue.h"
#include "EdGraph/EdGraph.h"
#include "EdGraph/EdGraphNode.h"
#include "EdGraph/EdGraphPin.h"
#include "Runtime/Launch/Resources/Version.h"

// Engine-version gate. All API differences between engine versions live behind this macro,
// so supporting another UE version means touching only the #if branches, never the protocol.
#define PIXIE_UE_AT_LEAST(Major, Minor) \
	(ENGINE_MAJOR_VERSION > (Major) || (ENGINE_MAJOR_VERSION == (Major) && ENGINE_MINOR_VERSION >= (Minor)))

class UBlueprint;
class UEdGraph;
class UEdGraphNode;
class UEdGraphSchema_K2;
class UClass;
class UScriptStruct;
class UEnum;
class UFunction;
class FScopedTransaction;
class FTransaction;
class ITransaction;

using FPixieJson = TSharedPtr<FJsonObject>;

namespace Pixie
{
	// Bump when the JSON protocol changes in a way the Python side must know about.
	constexpr int32 ApiVersion = 3; // 2: undo / redo / history, "undo_title"; 3: brush_add

	// ---------- JSON ----------
	FPixieJson MakeOk();
	FPixieJson ErrorJson(const FString& Message, const TArray<FString>& Hints = TArray<FString>());
	bool IsError(const FPixieJson& Obj);
	FString ToJsonString(const FPixieJson& Obj);
	FPixieJson ParseJson(const FString& Text);

	FString GetStr(const FPixieJson& Obj, const FString& Key, const FString& Default = FString());
	bool GetBool(const FPixieJson& Obj, const FString& Key, bool Default = false);
	bool HasBool(const FPixieJson& Obj, const FString& Key);
	int32 GetInt(const FPixieJson& Obj, const FString& Key, int32 Default = 0);
	void SetStrings(const FPixieJson& Obj, const FString& Key, const TArray<FString>& Values);
	/** JSON value (string/number/bool/array) -> plain string; arrays are joined with commas. */
	FString JsonValueToString(const TSharedPtr<FJsonValue>& Value);
	/** Title of the undo entry: the request's "undo_title" (Pixie numbers its actions) or the default. */
	FText UndoTitle(const FPixieJson& Req, const FText& Default);

	// ---------- Names ----------
	/** Lower-case, without spaces/underscores: "Print String" == "print_string" == "PrintString". */
	FString Normalize(const FString& In);
	/** Closest candidates by normalized substring/prefix match, for "did you mean" hints. */
	TArray<FString> Suggest(const FString& Query, const TArray<FString>& Candidates, int32 Max = 8);
	/** Levenshtein distance; used to catch typos such as "PrintStrng" or "BeginPaly". */
	int32 EditDistance(const FString& A, const FString& B);
	bool IsTypo(const FString& NormalizedQuery, const FString& NormalizedCandidate);
	/** Unique Blueprint member/graph name. UE 5.0's FindUniqueKismetName always returns "<Name>_0" (fixed in 5.1). */
	FName UniqueKismetName(UBlueprint* Blueprint, const FString& Name);

	// ---------- Assets / types ----------
	UBlueprint* LoadBlueprint(const FString& Path, FString& OutError);
	UClass* ResolveClass(const FString& Name, UClass* RequiredBase = nullptr);
	UScriptStruct* ResolveStruct(const FString& Name);
	UEnum* ResolveEnum(const FString& Name);
	UObject* ResolveAssetObject(const FString& Path);

	/**
	 * "bool" | "int" | "int64" | "float" | "double" | "byte" | "name" | "string" | "text"
	 * "vector" | "vector2d" | "rotator" | "transform" | "linearcolor" | "color"
	 * "object:Actor" | "class:Actor" | "softobject:Texture2D" | "softclass:Actor"
	 * "struct:HitResult" | "enum:EMovementMode" | "interface:MyInterface"
	 * "array<T>" | "set<T>" | "map<K,V>" | "T[]"
	 * A bare unknown word is tried as struct, then class (object reference), then enum.
	 */
	bool ParsePinType(const FString& TypeString, FEdGraphPinType& OutType, FString& OutError);
	FString PinTypeToString(const FEdGraphPinType& Type);

	/** Converts a JSON value into UE export-text for a property of this type: [1,2,3] -> (X=1,Y=2,Z=3). */
	FString JsonToPropertyText(const TSharedPtr<FJsonValue>& Value, const FEdGraphPinType& Type);

	// ---------- Graphs / nodes / pins ----------
	/** The K2 schema singleton. Shared so the unity build of older engines (5.0-5.3) has one definition, not one per .cpp. */
	const UEdGraphSchema_K2* K2();
	TArray<UEdGraph*> GetAllGraphs(UBlueprint* Blueprint);
	UEdGraph* FindGraph(UBlueprint* Blueprint, const FString& Name);
	FString GraphKind(UBlueprint* Blueprint, UEdGraph* Graph);
	TArray<FString> GraphNames(UBlueprint* Blueprint);

	/** Short, stable node id: first 8 hex chars of NodeGuid. */
	FString NodeId(const UEdGraphNode* Node);
	FString NodeTitle(const UEdGraphNode* Node);
	FString NodeKind(const UEdGraphNode* Node);
	/** Finds a node by id prefix (>= 4 chars) inside one graph. */
	UEdGraphNode* FindNodeById(UEdGraph* Graph, const FString& Id, FString& OutError);

	FString PinLabel(const UEdGraphPin* Pin);
	/** Pin by name, display name or alias (exec/in, then/out, return, true/false). */
	UEdGraphPin* FindPin(UEdGraphNode* Node, const FString& Name, EEdGraphPinDirection PreferredDirection = EGPD_MAX);
	TArray<FString> PinNames(const UEdGraphNode* Node);

	FPixieJson PinToJson(const UEdGraphPin* Pin);
	FPixieJson NodeToJson(const UEdGraphNode* Node);

	/**
	 * All-or-nothing edit. Everything changed while it is alive is recorded; Rollback() restores the exact
	 * previous state (the engine's own "revert then cancel" pattern: GUndo->Apply() + Cancel()).
	 *  - normal editor: an FScopedTransaction, so a committed edit is one Ctrl+Z step for the user;
	 *  - no editor undo buffer (commandlets) or an outer transaction already open: a private FTransaction,
	 *    so rollback never depends on, or damages, the editor's undo history.
	 */
	class FAtomicEdit
	{
	public:
		explicit FAtomicEdit(const FText& Title, bool bForcePrivate = false);
		~FAtomicEdit();
		void Commit();
		/** Reverts every recorded change. False only when nothing could be recorded (OutProblem says why). */
		bool Rollback(FString& OutProblem);
		/** Rolls back and returns Error, noting that nothing was changed. */
		FPixieJson Fail(const FPixieJson& Error);
		bool IsUndoableByUser() const { return Scoped.IsValid(); }
		/** Ends the edit WITHOUT applying the recorded changes back: for a caller that has already
		 *  restored the previous state itself (FTransaction::Apply of linked new graph nodes is unsafe
		 *  in a private transaction: it crashes in UEdGraphPin::SerializePinArray). */
		void Discard();

	private:
		TUniquePtr<FScopedTransaction> Scoped;
		TUniquePtr<FTransaction> Private;
		ITransaction* PreviousUndo = nullptr;
		bool bFinished = false;
	};

	/** Strict check of a scalar literal: the engine accepts "lots" for an int and silently stores 0. */
	bool ValidateScalarText(const FEdGraphPinType& Type, const FString& Text, FString& OutError);

	/**
	 * Creates a node exactly like the editor's own node spawner (UBlueprintNodeSpawner::SpawnEdGraphNode):
	 * Setup -> AllocateDefaultPins -> PostPlacedNewNode -> AddNode. FGraphNodeCreator calls PostPlacedNewNode
	 * BEFORE the pins exist, which crashes nodes such as Spawn Actor From Class (they look up their pins there).
	 */
	template <typename T>
	T* SpawnNode(UEdGraph* Graph, TFunctionRef<void(T*)> Setup)
	{
		Graph->Modify();
		T* Node = NewObject<T>(Graph, NAME_None, RF_Transactional);
		Node->CreateNewGuid();
		Setup(Node);
		Node->AllocateDefaultPins();
		Node->PostPlacedNewNode();
		Graph->AddNode(Node, /*bFromUI*/ true, /*bSelectNewNode*/ false);
		return Node;
	}
}
