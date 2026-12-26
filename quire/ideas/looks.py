"""Looks: how Quire is drawn. Each is only a style, so nothing about the books changes."""
from __future__ import annotations

from . import Idea


class Look(Idea):
    group, switch = "Looks", True


class Midnight(Look):
    key = "midnight"
    label = "Midnight"
    what = "A darker Quire, close to black, so covers and folders stand out more."
    off = "Off: charcoal."
    default = True


class Frost(Look):
    key = "frost"
    label = "Frosted panels"
    what = "Book details, menus and messages become frosted glass, with your covers glowing through."
    off = "Off: panels are solid."
    default = True


class Glass(Look):
    key = "glass"
    label = "Every folder in glass"
    what = "All category folders are frosted in their own colour, so you see the books behind the front."
    off = "Off: only purple and grey folders are glass."


class Zipped(Look):
    key = "zipped"
    label = "Zipped when finished"
    what = "When you've finished every book in a category, its folder zips shut. Point at it and the zip slides open."
    off = "Off: a finished category looks like any other."
    default = True


class Clipped(Look):
    key = "clipped"
    label = "Clip a favourite"
    what = "A category's five-star book is clipped to the front of its folder, like a stamp."
    off = "Off: favourites stay inside."
    default = True


class Faces(Look):
    key = "faces"
    label = "Author initials"
    what = "Each author has a small coloured circle with their initial, in the sidebar, the list and a book's details."
    off = "Off: authors are only names."
    default = True


class Ledger(Look):
    key = "ledger"
    label = "Tidy list"
    what = "Books shown as a list sit in one rounded table, with roomier rows and the day you added each."
    off = "Off: the list is plain and compact."
    default = True


class Paper(Look):
    key = "paper"
    label = "Highlights on paper"
    what = "Each highlight is a sheet of paper with a turned corner. Your own notes are yellow."
    off = "Off: highlights are dark cards."
    default = True


class Mouth(Look):
    key = "mouth"
    label = "Drop into a folder"
    what = "Drag files onto Quire and two big folders wait for them. The one you're over opens."
    off = "Off: two dashed boxes."
    default = True


class SideSearch(Look):
    key = "sidesearch"
    label = "Search in the sidebar"
    what = "The search box moves to the top of the sidebar, so it's there on every page."
    off = "Off: search is in the bar above your books."
    default = True
