// Editor-wide commands: Pixie's own undo/redo and the undo history.
//
// Undo is guarded: it only reverts the top entry of the editor's undo history when that entry belongs to
// Pixie (its title matches what Pixie recorded). If the user changed something after Pixie, the top entry
// is the user's and the command refuses instead of silently undoing the user's own work.

#include "PixieCommands.h"

#include "Editor.h"
#include "Editor/Transactor.h"

#define LOCTEXT_NAMESPACE "PixieBridge"

using namespace Pixie;

namespace
{
UTransactor* Transactor(FString& OutError)
{
	if (!GEditor || !GEditor->Trans)
	{
		OutError = TEXT("the editor undo buffer is not available (is this a commandlet?)");
		return nullptr;
	}
	return GEditor->Trans;
}

FString TopTitle(UTransactor* Trans, bool bRedo)
{
	if (bRedo)
	{
		return Trans->CanRedo() ? Trans->GetRedoContext().Title.ToString() : FString();
	}
	return Trans->CanUndo() ? Trans->GetUndoContext(false).Title.ToString() : FString();
}

bool Matches(const FString& Title, const FString& ExpectTitle, const FString& ExpectPrefix)
{
	if (Title.IsEmpty())
	{
		return false;
	}
	if (!ExpectTitle.IsEmpty())
	{
		return Title.Equals(ExpectTitle, ESearchCase::CaseSensitive);
	}
	return Title.StartsWith(ExpectPrefix, ESearchCase::IgnoreCase);
}
} // namespace

FPixieJson PixieCmd::UndoRedo(const FPixieJson& Req, bool bRedo)
{
	FString Error;
	UTransactor* Trans = Transactor(Error);
	if (!Trans)
	{
		return ErrorJson(Error);
	}
	if (GIsTransacting || Trans->IsActive())
	{
		return ErrorJson(TEXT("the editor is in the middle of another edit; try again in a moment"));
	}
	const FString ExpectTitle = GetStr(Req, TEXT("expect_title"));
	const FString ExpectPrefix = GetStr(Req, TEXT("expect_prefix"), TEXT("Pixie"));
	// all=true: keep going while the next entry has the same title (one Pixie step may be several transactions).
	const bool bAll = GetBool(Req, TEXT("all"), false);
	const int32 MaxSteps = FMath::Clamp(GetInt(Req, TEXT("max_steps"), 20), 1, 100);

	TArray<FString> Done;
	for (int32 Step = 0; Step < MaxSteps; ++Step)
	{
		const FString Title = TopTitle(Trans, bRedo);
		if (!Matches(Title, ExpectTitle, ExpectPrefix))
		{
			break;
		}
		const bool bOk = bRedo ? GEditor->RedoTransaction() : GEditor->UndoTransaction(/*bCanRedo*/ true);
		if (!bOk)
		{
			break;
		}
		Done.Add(Title);
		if (!bAll)
		{
			break;
		}
	}

	if (Done.Num() == 0)
	{
		const FString Top = TopTitle(Trans, bRedo);
		const FString Wanted = ExpectTitle.IsEmpty() ? ExpectPrefix + TEXT("...") : ExpectTitle;
		FPixieJson Result = ErrorJson(Top.IsEmpty()
			? FString::Printf(TEXT("nothing to %s"), bRedo ? TEXT("redo") : TEXT("undo"))
			: FString::Printf(TEXT("the last entry in the editor's %s history is '%s', not '%s'; refusing so the user's own work is not touched"),
				bRedo ? TEXT("redo") : TEXT("undo"), *Top, *Wanted));
		Result->SetStringField(TEXT("top"), Top);
		Result->SetBoolField(TEXT("not_pixie"), !Top.IsEmpty());
		return Result;
	}
	FPixieJson Result = MakeOk();
	SetStrings(Result, bRedo ? TEXT("redone") : TEXT("undone"), Done);
	Result->SetStringField(TEXT("next_undo"), TopTitle(Trans, false));
	Result->SetStringField(TEXT("next_redo"), TopTitle(Trans, true));
	return Result;
}

FPixieJson PixieCmd::RevertOpen(const FPixieJson& Req)
{
	// Called from inside an open Python ScopedEditorTransaction whose script failed: reverts everything
	// it recorded (the same "revert, then cancel" pattern as FAtomicEdit). Python then calls cancel(),
	// so the failed step leaves no undo entry and no redo entry.
	if (!GEditor || !GEditor->Trans || GUndo == nullptr)
	{
		return ErrorJson(TEXT("no open editor transaction"));
	}
	const FTransaction* Open = static_cast<const FTransaction*>(GUndo);
	const FString Title = Open->GetTitle().ToString();
	const FString ExpectTitle = GetStr(Req, TEXT("expect_title"));
	if (ExpectTitle.IsEmpty() || !Title.Equals(ExpectTitle, ESearchCase::CaseSensitive))
	{
		return ErrorJson(FString::Printf(TEXT("the open transaction is '%s', not '%s'"), *Title, *ExpectTitle));
	}
	const int32 Records = Open->GetRecordCount();
	const bool bWasTransacting = GIsTransacting;
	GIsTransacting = true;
	GUndo->Apply();
	GIsTransacting = bWasTransacting;
	FPixieJson Result = MakeOk();
	Result->SetNumberField(TEXT("reverted_records"), Records);
	return Result;
}

FPixieJson PixieCmd::History(const FPixieJson& Req)
{
	FString Error;
	UTransactor* Trans = Transactor(Error);
	if (!Trans)
	{
		return ErrorJson(Error);
	}
	const int32 Limit = FMath::Clamp(GetInt(Req, TEXT("limit"), 10), 1, 100);
	const int32 Length = Trans->GetQueueLength();
	const int32 UndoCount = Trans->GetUndoCount();

	// Index Length-1-UndoCount is the next entry Ctrl+Z reverts; entries above it are redoable.
	TArray<FString> Undo;
	for (int32 Index = Length - 1 - UndoCount; Index >= 0 && Undo.Num() < Limit; --Index)
	{
		if (const FTransaction* T = Trans->GetTransaction(Index))
		{
			Undo.Add(T->GetTitle().ToString());
		}
	}
	TArray<FString> Redo;
	for (int32 Index = Length - UndoCount; Index < Length && Redo.Num() < Limit; ++Index)
	{
		if (const FTransaction* T = Trans->GetTransaction(Index))
		{
			Redo.Add(T->GetTitle().ToString());
		}
	}
	FPixieJson Result = MakeOk();
	SetStrings(Result, TEXT("undo"), Undo);
	SetStrings(Result, TEXT("redo"), Redo);
	return Result;
}

#undef LOCTEXT_NAMESPACE
