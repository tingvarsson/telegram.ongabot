"""Every update handler the bot registers, in registration order."""

from telegram.ext import Application

from .authorizationhandler import AuthorizationHandler
from .authorizecommandhandler import AuthorizeCommandHandler
from .canceleventcommandhandler import CancelEventCommandHandler
from .changelogcommandhandler import ChangelogCommandHandler
from .cs2commandhandler import Cs2CommandHandler
from .cs2patchescommandhandler import Cs2PatchesCommandHandler
from .deauthorizecommandhandler import DeAuthorizeCommandHandler
from .debugcommandhandler import DebugCommandHandler
from .deschedulecommandhandler import DeScheduleCommandHandler
from .dmgrouppickcallbackhandler import DmGroupPickCallbackHandler
from .eventpollanswerhandler import EventPollAnswerHandler
from .eventpollhandler import EventPollHandler
from .gifscommandhandler import GifsCommandHandler
from .helpcommandhandler import HelpCommandHandler
from .leaderboardcommandhandler import LeaderboardCommandHandler
from .linksteamcommandhandler import LinkSteamCommandHandler
from .neweventcommandhandler import NewEventCommandHandler
from .ongacommandhandler import OngaCommandHandler
from .reschedulecommandhandler import RescheduleCommandHandler
from .schedulecommandhandler import ScheduleCommandHandler
from .shortcommandhandler import ShortCommandHandler
from .shrinkcommandhandler import ShrinkCommandHandler
from .startcommandhandler import StartCommandHandler
from .statisticscommandhandler import StatisticsCommandHandler
from .statisticssortcallbackhandler import StatisticsSortCallbackHandler
from .timezonecommandhandler import TimezoneCommandHandler
from .unlinksteamcommandhandler import UnLinkSteamCommandHandler
from .updateeventcommandhandler import UpdateEventCommandHandler
from .updatelogginghandler import UpdateLoggingHandler
from .verifycommandhandler import UnverifyCommandHandler, VerifyCommandHandler


def register_handlers(application: Application) -> None:
    """Register every update handler, in the order and groups the application dispatches them."""
    # One INFO line per user action — runs first (group -2), so blocked updates are logged too
    application.add_handler(UpdateLoggingHandler(), group=-2)

    # Authorization gate — runs before all other handlers (group -1)
    application.add_handler(AuthorizationHandler(), group=-1)

    # Register handlers
    application.add_handler(AuthorizeCommandHandler())
    application.add_handler(DeAuthorizeCommandHandler())
    application.add_handler(DebugCommandHandler())
    application.add_handler(StartCommandHandler())
    application.add_handler(HelpCommandHandler())
    application.add_handler(ChangelogCommandHandler())
    application.add_handler(OngaCommandHandler())
    application.add_handler(NewEventCommandHandler())
    application.add_handler(CancelEventCommandHandler())
    application.add_handler(EventPollHandler())
    application.add_handler(EventPollAnswerHandler())
    application.add_handler(ScheduleCommandHandler())
    application.add_handler(DeScheduleCommandHandler())
    application.add_handler(TimezoneCommandHandler())
    application.add_handler(UpdateEventCommandHandler())
    application.add_handler(RescheduleCommandHandler())
    application.add_handler(StatisticsCommandHandler())
    application.add_handler(StatisticsSortCallbackHandler())
    application.add_handler(DmGroupPickCallbackHandler())
    application.add_handler(LeaderboardCommandHandler())
    application.add_handler(ShrinkCommandHandler())
    application.add_handler(Cs2CommandHandler())
    application.add_handler(Cs2PatchesCommandHandler())
    application.add_handler(LinkSteamCommandHandler())
    application.add_handler(UnLinkSteamCommandHandler())
    application.add_handler(ShortCommandHandler())
    application.add_handler(GifsCommandHandler())
    application.add_handler(UnverifyCommandHandler())
    application.add_handler(VerifyCommandHandler())
