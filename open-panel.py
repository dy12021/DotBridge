import webbrowser

from service import DASH, ticket

webbrowser.open(DASH + "/#" + ticket())
