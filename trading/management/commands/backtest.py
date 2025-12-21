import logging
import time
from datetime import datetime as dt, timedelta
import pytz
from django.core.management.base import BaseCommand
from django.conf import settings
from kiteconnect import KiteConnect, exceptions as kite_exceptions
from tenacity import retry, stop_after_attempt, wait_exponential, retry_if_exception_type

from trading.models import Account
from trading.utils import get_kite

logger = logging.getLogger(__name__)
IST = pytz.timezone('Asia/Kolkata')

class Command(BaseCommand):
    help = 'Backtests 1-min breakout strategy for a large stock list: 9:15 Red Candle High Breakout with Trailing SL.'

    # Expanded list of target stocks
    TARGET_STOCKS = [
        'MRF', '3MINDIA', 'HONAUT', 'ABBOTINDIA', 'JSWHL', 'POWERINDIA', 'PTCIL', 'FORCEMOT', 
        'NEULANDLAB', 'LMW', 'TVSHLTD', 'MAHSCOOTER', 'ZFCVINDIA', 'PGHH', 'BAJAJHLDNG', 
        'DYNAMATECH', 'ASTRAZEN', 'APARINDS', 'GILLETTE', 'WENDT', 'TASTYBITE', 'VOLTAMP', 
        'CRAFTSMAN', 'NSIL', 'ESABINDIA', 'NAVINFLUOR', 'ICRA', 'LINDEINDIA', 'ATUL', 
        'VSTTILLERS', 'JKCEMENT', 'PGHL', 'LUMAXIND', 'BLUEDART', 'CERA', 'PILANIINVS', 
        'FOSECOIND', 'VADILALIND', 'KICL', 'PFIZER', 'SUNDARMFIN', 'ORISSAMINE', 'LTTS', 
        'SANOFICONR', 'CRISIL', 'ECLERX', 'FINEORG', 'BAYERCROP', 'TVSSRICHAK', 'SANOFI', 
        'SHILCTECH', 'BASF', 'KINGFA', 'SCHAEFFLER', 'SMLMAH', 'AIAENG', 'CEATLTD', 
        'SWARAJENG', 'GRWRHITECH', 'ESCORTS', 'BANARISUG', 'AKZOINDIA', 'INGERRAND', 
        'VHL', 'FLUOROCHEM', 'KIRLOSIND', 'KMEW', 'RADICO', 'NETWEB', 'THANGAMAYL', 
        'SHRIPISTON', 'PRIVISCL', 'TIMKEN', 'GVT&D', 'ETHOSLTD', 'TCPLPACK', 'WAAREEENER', 
        'ANANDRATHI', 'NDGL', 'ENRIN', 'LALPATHLAB', 'THERMAX', 'GODFRYPHLP', 'BBL', 
        'CARTRADE', 'AJANTPHARM', 'BHARATRAS', 'ENDURANCE', 'PRUDENT', 'AIIL', 'GLAXO', 
        'DATAPATTNS', 'DOMS', 'RATNAMANI', 'SHAILY', 'INTERARCH', 'GRSE', 'HONDAPOWER', 
        'BALKRISIND', 'MTARTECH', 'HYUNDAI', 'JUBLCPL', 'COROMANDEL', 'RPGLIFE', 'KDDL', 
        'CENTUM', 'FIEMIND', 'SAFARI', 'NBIFIN', 'POWERMECH', 'INDIAMART', 'V2RETAIL', 
        'STYLAMIND', 'ANUP', 'TIIL', 'MASTEK', 'E2E', 'STYRENIX', 'MPSLTD', 'GALAXYSURF', 
        'SUMMITSEC', 'CAPLIPOINT', 'CHOLAHLDNG', 'TEGA', 'METROPOLIS', 'LGBBROSLTD', 
        'POLYMED', 'AUTOAXLES', 'NH', 'BBTC', 'GRAVITA', 'SKFINDIA', 'CIGNITITEC', 
        'TATACOMM', 'JBCHEPHARM', 'GRPLTD', 'ACC', 'GKWLIMITED', 'SANSERA', 'BEML', 
        'AFFLE', 'BHARTIHEXA', 'GLAND', 'ABREL', 'ZOTA', 'SJS', 'ACUTAAS', 'TBOTEK', 
        'UBL', 'IKS', 'MAPMYINDIA', 'BETA', 'KIRLOSBROS', 'VEEDOL', 'ONESOURCE', 'IFBIND', 
        'AZAD', 'HESTERBIO', 'TEAMLEASE', 'COCHINSHIP', 'INDOTECH', 'THEJO', 'ALKYLAMINE', 
        'VINATIORGA', 'PGIL', 'GRINDWELL', 'YASHO', 'ERIS', 'LGEINDIA', 'AAVAS', 'BIRLANU', 
        'CPPLUS', 'CARERATING', 'EIMCOELECO', 'DEEPAKNTR', 'JINDALPHOT', 'PIRAMALFIN', 
        'SOLEX', 'HIRECT', 'ARMANFIN', 'LUMAXTECH', 'IPCALAB', 'MIDWESTLTD', 'PIXTRANS', 
        'NPST', 'SOBHA', 'EMCURE', 'TATVA', 'DPABHUSHAN', 'WELINV', 'JCHAC', 'RRKABEL', 
        'VENKEYS', 'NILKAMAL', 'JLHL', 'VINDHYATEL', 'EPIGRAL', 'IMFA', 'ZENTEC', 
        'RAINBOW', 'CONCORDBIO', 'RANEHOLDIN', 'MANORAMA', 'WOCKPHARMA', 'NGLFINE', 
        'ACCELYA', 'ANURAS', 'POCL', 'CREDITACC', 'LLOYDSME', 'TRAVELFOOD', 'AMBIKCO', 
        'SUNCLAY', 'PUNJABCHEM', 'IFBAGRO', 'VENUSPIPES', 'WABAG', 'DCMSHRIRAM', 'NESCO', 
        'DEEPAKFERT', 'INDIGOPNTS', 'SASKEN', 'DODLA', 'SPECTRUM', 'OLECTRA', 'DHANUKA', 
        'APOLSINHOT', 'HOMEFIRST', 'KPIL', 'METROBRAND', 'DHUNINV', 'GULFOILLUB', 
        'MALLCOM', 'MEDANTA', 'AURIONPRO', 'UTIAMC', 'KIRLOSENG', 'INOXINDIA', 'RAYMONDLSL', 
        'MGL', 'SIGNATURE', 'BALAMINES', 'LUXIND', 'GESHIP', 'TECHNOE', 'NIBE', 'GOODLUCK', 
        'JPOLYINVST', 'NEOGEN', 'DIAMONDYD', 'JUBLPHARMA', 'ADOR', 'GMMPFAUDLR', 
        'HAPPYFORGE', 'BIRLACORPN', 'INDIAGLYCO', 'SANDESH', 'TTKHLTCARE', 'CHEVIOT', 
        'RAMCOCEM', 'KAJARIACER', 'PVRINOX', 'TCI', 'RACLGEAR', 'KIRLPNU', 'IMPAL', 
        'EIDPARRY', 'DREDGECORP', 'INTELLECT', 'SEAMECLTD', 'KERNEX', 'GRINFRA', 'CCL', 
        'EXPLEOSOL', 'HATSUN', 'GODREJIND', 'MACPOWER', 'WEALTH', 'GROBTEA', 'GMBREW', 
        'SUDARSCHEM', 'ENTERO', 'ASAHIINDIA', 'RPEL', 'AJMERA', 'VIJAYA', 'DSSL', 'KPRMILL', 
        'KSCL', 'GABRIEL', 'XPROINDIA', 'GLOBUSSPR', 'BATAINDIA', 'ASALCBR', 'AHLUCONT', 
        'JYOTICNC', 'SHARDAMOTR', 'WAAREERTL', 'MAITHANALL', 'UNIMECH', 'SUNDRMFAST', 
        'ELDEHSG', 'ACE', 'ARE&M', 'EXCELINDUS', 'CARYSIL', 'CHENNPETRO', 'WHIRLPOOL', 
        'ATLANTAELE', 'NUCLEUS', 'PREMIERENE', 'SHARDACROP', 'CANFINHOME', 'CLEAN', 
        'ASTRAMICRO', 'NATCOPHARM', 'KAUSHALYA', 'CHALET', 'SAILIFE', 'PSPPROJECT', 
        'UNIVCABLES', 'ALIVUS', 'BRIGADE', 'STAR', 'APLLTD', 'CARBORUNIV', 'GANECOS', 
        'AVALON', 'NAM-INDIA', 'SYMPHONY', 'ALLDIGI', 'SUBROS', 'POKARNA', 'AETHER', 
        'MOTILALOFS', 'INDIASHLTR', 'ALICON', 'NEWGEN', 'IZMO', 'ORCHPHARMA', 'YUKEN', 
        'GOKEX', 'ELECTHERM', 'CENTURYPLY', 'WHEELS', 'PASHUPATI', 'CEMPRO', 'POLYPLEX', 
        'FACT', 'DATAMATICS', 'PITTIENG', 'RIIL', 'NDRAUTO', 'GANESHHOU', 'HBLENGINE', 
        'ISGEC', 'AVANTIFEED', 'MEDPLUS', 'SHYAMMETL', 'SILVERTUC', 'INDNIPPON', 
        'TINNARUBR', 'WELCORP', 'SENORES', 'WINDLAS', 'CNL', 'JKLAKSHMI', 'KRN', 
        'PROTEAN', 'ALBERTDAVD', 'HDBFS', 'PKTEA', 'ICEMAKE', 'HEXT', '63MOONS', 'VMART', 
        'BIL', 'NELCO', 'HGINFRA', 'DECCANCE', 'MANGLMCEM', 'GALAPREC', 'ABSLAMC', 
        'AEGISLOG', 'GANDHITUBE', 'RPSGVENT', 'CHOICEIN', 'TEMBO', 'ASHAPURMIN', 
        'SUPRIYA', 'RML', 'AARTIPHARM', 'FINCABLES', 'SYRMA', 'KSB', 'ZENSARTECH', 
        'KRSNAA', 'BIKAJI', 'SPAL', 'CONTROLPR', 'AGI', 'KSL', 'TATAINVEST', 'INNOVACAP', 
        'SVLL', 'CAPILLARY', 'COSMOFIRST', 'SCHNEIDER', 'SUNDROP', 'HCG', 'RVTH', 
        'JUSTDIAL', 'BANCOINDIA', 'DENORA', 'VENTIVE', 'JSLL', 'MONTECARLO', 'ASTEC', 
        'QPOWER', 'INSECTICID', 'YATHARTH', 'ANTHEM', 'SUDEEPPHRM', 'SALZERELEC', 
        'JUBLINGREA', 'INFOBEAN', 'KEC', 'BUTTERFLY', 'AMRUTANJAN', 'TDPOWERSYS', 
        'AGARIND', 'FAIRCHEMOR', 'ROUTE', 'SUNDRMBRAK', 'ROSSTECH', 'GARFIBRES', 
        'PARAS', 'KIMS', 'RATEGAIN', 'KALYANIFRG', 'RAMCOSYS', 'SPLPETRO', 'BLACKBUCK', 
        'SHAKTIPUMP', 'VARROC', 'SIYSIL', 'EUREKAFORB', 'ATHERENERG', 'TTKPRESTIG', 
        'SWELECTES', 'GLOSTERLTD', 'BALUFORGE', 'RUBICON', 'SUYOG', 'ABDL', 'ORKLAINDIA', 
        'STOVEKRAFT', 'EMUDHRA', 'ASTERDM', 'RAMRAT', 'PNGJL', 'PRICOLLTD', 'AJAXENGG', 
        'VIMTALABS', 'ARSSBL', 'MANYAVAR', 'ARVSMART', 'WEWORK', 'DIVGIITTS', 'GALLANTT', 
        'GODREJAGRO', 'SOLARA', 'ROSSARI', 'MINDACORP', 'TRANSRAILL', 'PAUSHAKLTD', 
        'SFL', 'GHCL', 'MOLDTKPAC', 'CELLO', 'JBMA', 'FIVESTAR', 'TCIEXP', 'NAVA', 
        'JKIL', 'SRM', 'SUNTV', 'KIRIINDUS', 'SANDHAR', 'MAHSEAMLES', 'BLUEJET', 
        'JARO', 'PICCADIL', 'TANLA', 'ITDC', 'RAMKY', 'WESTLIFE', 'ANANTRAJ', 'MARATHON', 
        'MATRIMONY', 'TIPSMUSIC', 'BORORENEW', 'STUDDS', 'WONDERLA', 'CARRARO', 
        'GRAPHITE', 'BERGEPAINT', 'EMAMILTD', 'RUSTOMJEE', 'OPTIEMUS', 'COHANCE', 
        'HEG', 'HNDFDS', 'TRITURBINE', 'SGIL', 'OSWALPUMPS', 'STEL', 'BLUESTONE', 
        'INDGN', 'KRISHANA', 'ARROWGREEN', 'GMDCLTD', 'KRYSTAL', 'LANDMARK', 'BBOX', 
        'RKFORGE', 'SILINV', 'EVERESTIND', 'WELENT', 'LEMERITE', 'SARDAEN', 'APOLLOTYRE', 
        'AVL', 'GUJALKALI', 'TMB', 'MAGADSUGAR', 'AGARWALEYE', 'JINDRILL', 'PREMEXPLN', 
        'ASAL', 'VISHNU', 'LATENTVIEW', 'JINDALPOLY', 'AWFIS', 'ARVINDFASN', 'SRHHYPOLTD', 
        'GNFC', 'HAPPSTMNDS', 'KKCL', 'ACI', 'UNIPARTS', 'AADHARHFC', 'DICIND', 'ELGIEQUIP', 
        'MAYURUNIQ', 'RAYMONDREL', 'ELECON', 'MANORG', 'TEJASNET', 'VESUVIUS', 'BAJAJELEC', 
        'NRAIL', 'SIRCA', 'TENNIND', 'LINCOLN', 'HERITGFOOD', 'SMARTWORKS', 'GOCOLORS', 
        'UFLEX', 'MSTCLTD', 'INDRAMEDCO', 'SHANTIGEAR', 'KRISHIVAL', 'MEDIASSIST', 
        'REPRO', 'ASKAUTOLTD', 'HSCL', 'STARHEALTH', 'FMGOETZE', 'CHEMFAB', 'HLEGLAS', 
        'TSFINV', 'FAZE3Q', 'SUMICHEM', 'SWANCORP', 'UNICHEMLAB', 'JKTYRE', 'TI', 
        'RAYMOND', 'SBCL', 'GRMOVER', 'SANATHAN', 'CENTENKA', 'HGS', 'VTL', 'DBL', 
        'RAJRATAN', 'JASH', 'AWHCL', 'SUPRAJIT', 'MAXESTATES', 'INNOVANA', 'UNITEDTEA', 
        'MANINDS', 'SANGAMIND', 'HEUBACHIND', 'RHIM', 'ATULAUTO', 'DEEPINDS', 'USHAMART', 
        'PRECOT', 'GUJAPOLLO', 'SHOPERSTOP', 'BALRAMCHIN', 'SKIPPER', 'SKMEGGPROD', 
        'THYROCARE', 'JSFB', 'CHAMBLFERT', 'IGARASHI', 'BSOFT', 'CYIENTDLM', 'DLINKINDIA', 
        'ZYDUSWELL', 'IDEAFORGE', 'NIPPOBATRY', 'KPIGREEN', 'AKUMS', 'SAKAR', 'MAMATA', 
        'HINDCOMPOS', 'SOMANYCERA', 'CEWATER', 'FDC', 'SWIGGY', 'ABCOTS', 'INDIACEM', 
        'GENESYS', 'EMSLIMITED', 'BAJAJHCARE', 'INDIANHUME', 'BFINVEST', 'NINSYS', 
        'MBAPL', 'WSTCSTPAPR', 'TIPSFILMS', 'TRUALT', 'IGPL', 'LENSKART', 'MEDICAMEQ', 
        'RELAXO', 'NIITMTS', 'RSYSTEMS', 'REPCOHOME', 'MAHLIFE', 'SUNTECK', 'RISHABH', 
        'AARTISURF', 'CIEINDIA', 'AFCONS', 'THELEELA', 'ANTELOPUS', 'GUJGASLTD', 
        'AARTIDRUGS', 'CUPID', 'MODINATUR', 'HPL', 'GOACARBON', 'CSBBANK', 'KRBL', 
        'GUJTHEM', 'BELLACASA', 'TAJGVK', 'SGFIN', 'KOLTEPATIL', 'SHREEPUSHK', 
        'ROHLTD', 'JAINREC', 'AVADHSUGAR', 'GICRE', 'HINDCOPPER', 'LTFOODS', 'DOLPHIN', 
        'EIHOTEL', 'MBEL', 'SAATVIKGL', 'SHIVALIK', 'TMCV', 'HARSHA', 'SOTL', 
        'APCOTEXIND', 'GOLDIAM', 'MEIL', 'JGCHEM', 'SAREGAMA', 'JKPAPER', 'BESTAGRO', 
        'PANACEABIO', 'PDSL', 'CREST', 'MMFL', 'EIHAHOTELS', 'TRIVENI', 'AARTIIND', 
        'HARIOMPIPE', 'KAYA', 'ELLEN', 'DOLLAR', 'VIPIND', 'IONEXCHANG', 'CMSINFO', 
        'SONATSOFTW', 'KALPATARU', 'THOMASCOTT', 'GUFICBIO', 'ZAGGLE', 'KPEL', 'TMPV', 
        'M&MFIN', 'MODIS', 'NUVOCO', 'KIOCL', 'RPTECH', 'ORIENTTECH', 'GODIGIT', 
        'KILITCH', 'FSL', 'GEECEE', 'SGMART', 'DYCL', 'SHREEJISPG', 'SHILPAMED', 
        'VGUARD', 'VIDHIING', 'RAILTEL', 'ASIANHOTNR', 'MOIL', 'SIS', 'EVEREADY', 
        'TATACAP', 'SOFTTECH', 'MAHLOG', 'MASFIN', 'SKYGOLD', 'ARIES', 'BAJAJINDEF', 
        'SMSPHARMA', 'BLS', 'IGIL', 'PARAGMILK', 'IIFLCAPS', 'BANSALWIRE', 'DENTA', 
        'ARVIND', 'NITINSPIN', 'RAMCOIND', 'ZUARIIND', 'ARIHANTSUP', 'KEYFINSERV', 
        'MHRIL', 'DIFFNKG', 'GOPAL', 'PCBL', 'GVPIL', 'SENCO', 'ADVENZYMES', 'SEMAC', 
        '5PAISA', 'ZODIAC', 'SANGHVIMOV', 'ITI', 'IRIS', 'MONARCH', 'GNA', 'PRAJIND', 
        'GENUSPOWER', 'GOCLCORP', 'TRF', 'EUROPRATIK', 'SASTASUNDR', 'MIDHANI', 
        'APOLLOPIPE', 'SHIVAUM', 'VLSFINANCE', 'BOROLTD', 'FLAIR', 'CRAMC', 'KAPSTON', 
        'DALMIASUG', 'NURECA', 'ASIANENE', 'EPACKPEB', 'STYL', 'EFCIL', 'ZUARI', 
        'APTUS', 'ASHIANA', 'CSLFINANCE', 'DVL', 'FIRSTCRY', 'GSPL', 'VSSL', 'KSOLVES', 
        'SOLARWORLD', 'ICIL', 'IVALUE', 'SALONA', 'NRBBEARING', 'S&SPOWER', 'OAL', 
        'SCPL', 'DDEVPLSTIK', 'IRMENERGY', 'JYOTHYLAB', 'PONNIERODE', 'SURAKSHA', 
        'CRIZAC', 'QUICKHEAL', 'TALBROAUTO', 'PRIMESECU', 'REDINGTON', 'TARIL', 
        'ARTEMISMED', 'TEAMGTY', 'LIBERTSHOE', 'EBGNG', 'MUTHOOTCAP', 'ONWARDTEC', 
        'WINDMACHIN', 'PANAMAPET', 'RITCO', 'GREENPLY', 'STYLEBAAZA', 'HINDWAREAP', 
        'INDOBORAX', 'VALIANTORG', 'JSWINFRA', 'CUB', 'SIMPLEXINF', 'DYNPRO', 
        'BECTORFOOD', 'SPANDANA', 'CPEDU', 'STERTOOLS', 'STARTECK', 'MWL', 'VRLLOG', 
        'ORIENTBELL', 'FINOPB', 'SRGHFL', 'QUADFUTURE', 'ALLTIME', 'LAXMIDENTL', 
        'TIL', 'LGHL', 'APEX', 'AGIIL', 'SURAJEST', 'RALLIS', 'CAMPUS', 'CAPITALSFB', 
        'NAHARCAP', 'DIAMINESQ', 'HONASA', 'CHEMPLASTS', 'JUNIPER', 'SURYAROSNI', 
        'DMCC', 'JWL', 'SURAJLTD', 'NORTHARC', 'NAHARPOLY', 'CANTABIL', 'CAPACITE', 
        'CLSEL', 'IXIGO', 'EPACK', 'VSTIND', 'PODDARMENT', 'REFEX', 'PNCINFRA', 
        'BAJAJCON', 'UTTAMSUGAR', 'GODAVARIB', 'HIKAL', 'PRINCEPIPE', 'GREENLAM', 
        'SUNFLAG', 'MMP', 'PPL', 'DELPHIFX', 'ASAHISONG', 'SAHYADRI', 'AEGISVOPAK', 
        'AKSHARCHEM', 'AWL', 'PLATIND', 'KARURVYSYA', 'HUBTOWN', 'ZENITHEXPO', 
        'NLCINDIA', 'PURVA', 'VIKRAMSOLR', 'INDIANCARD', 'INDOCO', 'INDOSTAR', 'DCI', 
        'DBCORP', 'SESHAPAPER', 'HERANBA', 'UNIVPHOTO', 'VINYLINDIA', 'GANESHCP', 
        'FABTECH', 'GPIL', 'SAPPHIRE', 'GREENPANEL', 'DHARMAJ', 'MOBIKWIK', 'WANBURY', 
        'PINELABS', 'ASPINWALL', 'VAIBHAVGBL', 'APOLLO', 'PRECWIRE', 'CEIGALL', 
        'JNKINDIA', 'RELIGARE', 'TIRUMALCHM', 'KAMATHOTEL', 'ECOSMOBLTY', 'EIFFL', 
        'BHAGCHEM', 'TARSONS', 'ACMESOLAR', 'RITES', 'NAZARA', 'SCI', 'MHLXMIRU', 
        'STANLEY', 'KANSAINER', 'ADVENTHTL', 'SIGNPOST', 'STARCEMENT', 'MAZDA', 
        'ALPHAGEO', 'KABRAEXTRU', 'DCAL', 'SREEL', 'PPAP', 'SWSOLAR', 'NIRAJISPAT', 
        'RUBYMILLS', 'DEEDEV', 'BLSE', 'EPL', 'SANDUMA', 'SULA', 'LOYALTEX', 'SAGCEM', 
        'HUHTAMAKI', 'DAMCAPITAL', 'STEELCAS', 'ADFFOODS', 'UNIDT', 'AFFORDABLE', 
        'SEQUENT', 'QUESS', 'IFGLEXPOR', 'PATELRMART', 'JAYKAY', 'MOSCHIP', 'KNAGRI', 
        'LAOPALA', 'BLAL', 'UTLSOLAR', 'JAYAGROGN', 'ARVEE', 'INOXGREEN', 'MARINE', 
        'GARUDA', 'JAGSNPHARM', 'KTKBANK', 'CHEMCON', 'AFSL', 'PENIND', 'PFOCUS', 
        'EIEL', 'RHL', 'PACEDIGITK', 'NAHARSPING', 'KANPRPLA', 'GLOBALVECT', 'NCLIND', 
        'BBTCL', 'MINDTECK', 'NITIRAJ', 'SHRINGARMS', 'DPWIRES', 'GOKULAGRO', 'KITEX', 
        'RESPONIND', 'INDIQUBE', 'SHANTIGOLD', 'MARKSANS', 'EMMVEE', 'ITCHOTELS', 
        'SHALBY', 'ENGINERSIN', 'RAJESHEXPO', 'MAXIND', 'INDOFARM', '20MICRONS', 
        'SAKSOFT', 'VERANDA', 'NATCAPSUQ', 'SSWL', 'GPPL', 'TIMETECHNO', 'PRABHA', 
        'CORDSCABLE', 'ORBTEXP', 'LIKHITHA', 'CGCL', 'CASTROLIND', 'AARON', 'MVGJL', 
        'UFBL', 'GREAVESCOT', 'EUROBOND', 'SHREYANIND', 'KCP', 'LFIC', 'TRANSWORLD', 
        'ORIENTELEC', 'SAMHI', 'PROSTARM', 'BHARATWIRE', 'BHARATSE', 'BALMLAWRIE', 
        'KROSS', 'IKIO', 'BHAGERIA', 'YATRA', 'AEROFLEX', 'SHIVATEX', 'WALCHANNAG', 
        'HEIDELBERG', 'MUTHOOTMF', 'AURUM', 'AMNPLST', 'MANCREDIT', 'LORDSCHLO', 
        'SPMLINFRA', 'LOKESHMACH', 'SHAREINDIA', 'UDS', 'GSFC', 'NIACL', 'IITL', 
        'WEL', 'DCBBANK', 'KHADIM', 'UGROCAP', 'LXCHEM', 'SUVEN', 'ELIN', 'MARKOLINES', 
        'IPL', 'HITECHCORP', 'PYRAMID', 'SHK', 'HEXATRADEX', 'BAJEL', 'CONSOFINVT', 
        'FINPIPE', 'ORIENTCEM', 'AVG', 'RELTD', 'ASHOKA', 'VINCOFE', 'MEESHO', 
        'URAVIDEF', 'CHEMBOND', 'TBZ', 'DCMSRIND', 'CAMLINFINE', 'PLASTIBLEN', 
        'LEMONTREE', 'RUPA', 'BSL', 'DCXINDIA', 'DTIL', 'GICHSGFIN', 'HARRMALAYA', 
        'AYMSYNTEX', 'JINDALSAW', 'STARPAPER', 'SCHAND', 'CHEMBONDCH', 'MOLDTECH', 
        'SYSTMTXC', 'TAINWALCHM', 'BELRISE', 'RATNAVEER', 'NOCIL', 'FUSION', 
        'HISARMETAL', 'HERCULES', 'GKENERGY', 'ADSL', 'SCODATUBES', 'IRCON', 'SGLTL', 
        'LOTUSDEV', 'RAMAPHO', 'MAANALU', 'PARADEEP', 'PTC', 'PRECAM', 'WIPL', 'RSWM', 
        'NATHBIOGEN', 'AVANTEL', 'HINDOILEXP', 'KALAMANDIR', 'VGL', 'SAMMAANCAP', 
        'MRPL', 'RACE', 'BIRLAMONEY', 'SUKHJITS', 'GIPCL', 'IVP', 'SUPERHOUSE', 
        'AEQUS', 'JMFINANCIL', 'TARC', 'KNRCON', 'GROWW', 'JOCIL', 'ADANIPOWER', 
        'BLISSGVS', 'SATIN', 'JTEKTINDIA', 'ARKADE', 'TNPL', 'FEDFINA', 'GANGESSECU', 
        'KRONOX', 'WORTHPERI', 'GEMAROMA', 'NAVNETEDUL', 'RBZJEWEL', 'DIACABS', 
        'MODISONLTD', 'DIGITIDE', 'GPTHEALTH', 'THOMASCOOK', 'MANBA', 'RCF', 
        'RELCHEMQ', 'CROWN', 'WELSPUNLIV', 'UNIENTER', 'SURYODAY', 'MUKANDLTD', 
        'SPARC', 'GULPOLY', 'MONEYBOXX', 'PWL', 'MANAKCOAT', 'TVTODAY', 'VMM', 
        'PRAKASH', 'HEMIPROP', 'DEVYANI', 'PIGL', 'TOLINS', 'AHLEAST', 'KAKATCEM', 
        'BIRLACABLE', 'ROLEXRINGS', 'SMARTLINK', 'SOMICONVEY', 'HPIL', 'PARKHOTELS', 
        'LAXMIINDIA', 'BOMDYEING', 'MANINFRA', 'DHAMPURSUG', 'KOPRAN', 'PRSMJOHNSN', 
        'RGL', 'BANARBEADS', 'JAICORPLTD', 'AGRITECH', 'LOTUSEYE', 'DCMNVL', 'URBANCO', 
        'HECPROJECT', 'ABLBL', 'INDOUS', 'VSTL', 'MAHEPC', 'KOTHARIPET', 'TEXRAIL', 
        'BOROSCI', 'ARISINFRA', 'JAMNAAUTO', 'GANDHAR', 'LAMBODHARA', 'MUNJALSHOW', 
        'REDTAPE', 'PVSL', 'VRAJ', 'APCL', 'STCINDIA', 'AARVI', 'CANHLIFE', 'RNBDENIMS', 
        'ADVANCE', 'WCIL', 'JSWCEMENT', 'REPL', 'RUCHIRA', 'MASTERTR', 'DBREALTY', 
        'UNIECOM', 'DBEIL', 'EKC', 'INDOAMIN', 'RICOAUTO', 'REMSONSIND', 'GAEL', 
        'SECMARK', 'HIMATSEIDE', 'SPECIALITY', 'THEINVEST', 'UCAL', 'GMRP&UI', 'ENIL', 
        'AVROIND', 'CPCAP', 'BANSWRAS', 'RKSWAMY', 'SHANKARA', 'TOKYOPLAST', 'LINC', 
        'DREAMFOLKS', 'EXICOM', 'MUFIN', 'EMIL', 'TVSSCS', 'NELCAST', 'AUSOMENT', 
        'NAHARINDUS', 'SHEMAROO', 'PALASHSECU', 'BALAJITELE', 'JKIPL', 'VETO', 'SDBL', 
        'ESTER', 'RAIN', 'GILLANDERS', 'ORIENTHOT', 'MENONBE', 'TEXINFRA', 'SINTERCOM', 
        'AMANTA', 'SBFC', 'PAKKA', 'TNPETRO', 'TOUCHWOOD', 'AIROLAM', 'EDELWEISS', 
        'GPTINFRA', 'THEMISMED', 'MODIRUBBER', 'OMINFRAL', 'J&KBANK', 'RPPINFRA', 
        'ALEMBICLTD', 'KECL', 'BEDMUTHA', 'STLTECH', 'GTPL', 'WEIZMANIND', 'FINKURVE', 
        'IDBI', 'ISFT', 'OMAXAUTO', 'DONEAR', 'PDMJEPAPER', 'EXCELSOFT', 'BSHSL', 
        'KHAITANLTD', 'BROOKS', 'MUFTI', 'INDSWFTLAB', 'SMLT', 'APTECHT', 'STEELCITY', 
        'EMMBI', 'BAJAJHFL', 'MAHAPEXLTD', 'CUBEXTUB', 'SAMBHV', 'OCCLLTD', 'NAVKARCORP', 
        'ARIHANTCAP', 'INTLCONV', 'ZEEL', 'VIKRAN', 'SANSTAR', 'ATLASCYCLE', 'ARCHIDPLY', 
        'DCM', 'PAR', 'HITECH', 'NTPCGREEN', 'KUANTUM', 'NITCO', 'KOKUYOCMLN', 
        'WEBELSOLAR', 'NDLVENTURE', 'SPORTKING', 'BEPL', 'EMAMIPAP', 'SHREDIGCEM', 
        'OMFREIGHT', 'JAYBARMARU', 'INSPIRISYS', 'NIITLTD', 'JAYSREETEA', 'KRITI', 
        'ZODIACLOTH', 'AERONEU', 'SAURASHCEM', 'NFL', 'DOLATALGO', 'EMAMIREAL', 
        'SARLAPOLY', 'CINELINE', 'SHRIRAMPPS', 'SMCGLOBAL', 'IGCL', 'MAWANASUG', 
        'WSI', 'SINCLAIR', 'IOLCP', 'SERVOTECH', 'KHAICHEM', 'LOVABLE', 'CLEDUCATE', 
        'XCHANGING', 'NDTV', 'ALKALI', 'FOCUS', 'ATAM', 'SUPREME', 'SSDL', 'SPIC', 
        'ALPA', 'TOTAL', 'AEROENTER', 'DBOL', 'RMDRIP', 'PNBGILTS', 'ANUHPHR', 
        'MUNJALAU', 'GANESHBE', 'ADL', 'JMA', 'LYKALABS', 'UFO', 'ORIENTLTD', 
        'ANDHRSUGAR', 'KANORICHEM', 'TARACHAND', 'NIVABUPA', 'VERTOZ', 'RUBFILA', 
        'AUTOIND', 'RADHIKAJWE', 'BALPHARMA', 'FOODSIN', 'ACL', 'ZIMLAB', 'BRIGHOTEL', 
        'MADRASFERT', 'VPRPL', 'JAYNECOIND', 'KOTHARIPRO', 'EMBDL', 'GHCLTEXTIL', 
        'REGAAL', 'SILGO', 'DELTAMAGNT', 'ELECTCAST', 'DELTACORP', 'JAGRAN', 
        'GEOJITFSL', 'TRIGYN', 'SUMIT', 'SHAHALLOYS', 'MITCON', 'KREBSBIO', 
        'BLUSPRING', 'LAGNAM', 'RBA', 'ANDHRAPAP', 'SATIA', 'VALIANTLAB', 'AVTNPL', 
        'TPLPLASTEH', 'TFCILTD', 'VISAKAIND', 'BIGBLOC', 'HMVL', 'UNIVASTU', 'ISHANCH', 
        'BANKA', 'NKIND', 'OILCOUNTUB', 'HGM', 'OMAXE', 'KRITINUT', 'MOL', 'ASIANTILES', 
        'RAJOOENG', 'SANGHIIND', 'MANAKSIA', 'GLOBECIVIL', 'MUKTAARTS', 'ROTO', 
        'SHIVAMILLS', 'HILINFRA', 'MANALIPETC', 'JTLIND', 'JAIBALAJI', 'DCW', 'NRL', 
        'GATEWAY', 'GLOTTIS', 'BMWVENTLTD', 'SHALPAINTS', 'SRD', 'DJML', 'OSWALAGRO', 
        'GFLLIMITED', 'EQUITASBNK', 'VASWANI', 'SURYALAXMI', 'ADVANIHOTR', 'LLOYDSENT', 
        'PRITI', 'RSSOFTWARE', 'MANAKSTEEL', 'BPL', 'MAHABANK', 'ONMOBILE', 'SIGIND', 
        'OBCL', 'MMTC', 'ANIKINDS', 'RKEC', 'ROSSELLIND', 'VMSTMT', 'UJJIVANSFB', 
        'FILATEX', 'ELGIRUBCO', 'RADIANTCMS', 'BODALCHEM', 'PASUPTAC', 'BYKE', 
        'GOLDTECH', 'LLOYDSENGG', 'ONEPOINT', 'KARMAENG', 'TARMAT', 'VIDYAWIRES', 
        'MEDICO', 'BLKASHYAP', 'AMJLAND', 'AHLADA', 'AMDIND', 'ROML', 'TEXMOPIPES'
    ]

    # Volume & Turnover criteria defined by user
    VOL_CRITERIA = [
        {'turnover': 80000000, 'mult': 4},
        {'turnover': 70000000, 'mult': 5},
        {'turnover': 60000000, 'mult': 7},
        {'turnover': 50000000, 'mult': 8},
        {'turnover': 40000000, 'mult': 9},
        {'turnover': 30000000, 'mult': 10},
        {'turnover': 20000000, 'mult': 12},
        {'turnover': 10000000, 'mult': 14},
    ]

    def add_arguments(self, parser):
        parser.add_argument('--days', type=int, default=59, help='Number of days to backtest')

    def _get_trading_days(self, kite, token, days_count):
        """Fetches the last N available daily candles to get valid trading dates."""
        to_date = dt.now(IST)
        from_date = to_date - timedelta(days=days_count * 2)
        try:
            candles = kite.historical_data(token, from_date, to_date, "day")
            return [c['date'].date() for c in candles[-days_count:]]
        except Exception as e:
            self.stdout.write(self.style.ERROR(f"Error fetching trading days: {e}"))
            return []

    def run_backtest_for_symbol(self, kite, symbol, token, date, fixed_sma):
        """
        Backtests the strategy for a single symbol on a specific date.
        """
        # Rule: Minimum volume SMA must be 1000
        if fixed_sma < 1000:
            return []

        from_dt = IST.localize(dt.combine(date, dt.min.time()))
        to_dt = IST.localize(dt.combine(date, dt.max.time()))

        try:
            candles = kite.historical_data(token, from_dt, to_dt, "minute")
        except Exception:
            return []

        if not candles:
            return []

        # 1. Identify First Candle (9:15 AM)
        first_candle = candles[0]
        if first_candle['date'].hour != 9 or first_candle['date'].minute != 15:
            return []

        # Rule: First candle must be RED (Close < Open)
        if first_candle['close'] >= first_candle['open']:
            return []

        first_high = first_candle['high']
        
        trade_active = False
        breakout_found = False
        breakout_high = 0
        breakout_stats = {}
        
        entry_price = 0
        entry_time = ""
        stop_loss = 0
        target_step = 0
        initial_risk = 0
        trail_count = 0
        
        day_results = []

        for i in range(1, len(candles)):
            candle = candles[i]
            
            # --- PHASE 1: Look for Breakout (Close above 9:15 high) ---
            if not breakout_found and not trade_active:
                if candle['close'] > first_high:
                    
                    # Calculate Volume Stats for the breakout candle
                    current_turnover = candle['volume'] * candle['close']
                    current_multiplier = candle['volume'] / fixed_sma if fixed_sma > 0 else 0
                    
                    # Check if any one of the volume criteria is satisfied
                    criteria_met = False
                    for rule in self.VOL_CRITERIA:
                        if current_turnover >= rule['turnover'] and current_multiplier >= rule['mult']:
                            criteria_met = True
                            break
                    
                    if not criteria_met:
                        continue 

                    breakout_found = True
                    breakout_high = candle['high']
                    
                    breakout_stats = {
                        'time': candle['date'].strftime('%H:%M'),
                        'vol': candle['volume'],
                        'sma': fixed_sma,
                        'multiplier': round(current_multiplier, 2),
                        'turnover': round(current_turnover, 2)
                    }
                    continue

            # --- PHASE 2: Wait for Entry (Price breaks breakout candle high) ---
            if breakout_found and not trade_active:
                if candle['high'] > breakout_high:
                    entry_price = breakout_high + 0.05 
                    entry_time = candle['date'].strftime('%H:%M:%S') # Precise entry time
                    initial_risk = entry_price * 0.005 # 0.5% SL
                    stop_loss = entry_price - initial_risk
                    target_step = initial_risk * 1.5   # 1:1.5 Trailing Step
                    trade_active = True
                    continue

            # --- PHASE 3: Manage Active Trade ---
            if trade_active:
                if candle['low'] <= stop_loss:
                    exit_price = stop_loss
                    day_results.append({
                        'date': date,
                        'entry': entry_price,
                        'entry_time': entry_time,
                        'exit': exit_price,
                        'pnl': exit_price - entry_price,
                        'stats': breakout_stats
                    })
                    trade_active = False
                    break # One trade per stock per day

                # Stepwise Trailing
                while candle['high'] >= (entry_price + (trail_count + 1) * target_step):
                    trail_count += 1
                    stop_loss += target_step

        return day_results

    def handle(self, *args, **options):
        days_back = options['days']
        
        master_account = Account.objects.filter(is_master=True).first() or Account.objects.filter(user__is_superuser=True).first()
        if not master_account:
            self.stdout.write(self.style.ERROR("No master account found"))
            return

        kite = get_kite(master_account)
        
        try:
            instruments = kite.instruments("NSE")
            instrument_map = {i['tradingsymbol']: i['instrument_token'] for i in instruments if i['tradingsymbol'] in self.TARGET_STOCKS}
        except Exception as e:
            self.stdout.write(self.style.ERROR(f"Kite Connection Error: {e}"))
            return

        if not instrument_map:
            self.stdout.write(self.style.ERROR("No target stocks found in NSE instruments."))
            return

        benchmark_token = list(instrument_map.values())[0]
        trading_dates = self._get_trading_days(kite, benchmark_token, days_back)
        
        if not trading_dates:
            self.stdout.write(self.style.ERROR("Could not determine trading dates."))
            return

        self.stdout.write(self.style.SUCCESS(f"Starting 59-day backtest for {len(instrument_map)} stocks..."))

        overall_pnl = 0
        total_trades = 0

        for symbol, token in instrument_map.items():
            symbol_pnl = 0
            trades_in_symbol = 0
            
            for t_date in trading_dates:
                # 5-Day Fixed SMA Calculation
                try:
                    hist_from = t_date - timedelta(days=10)
                    hist_to = t_date - timedelta(days=1)
                    daily_hist = kite.historical_data(token, hist_from, hist_to, "day")
                    valid_5_days = daily_hist[-5:]
                    total_vol = sum([d['volume'] for d in valid_5_days])
                    fixed_sma = int(total_vol / 1875)
                except:
                    fixed_sma = 0

                results = self.run_backtest_for_symbol(kite, symbol, token, t_date, fixed_sma)
                for res in results:
                    symbol_pnl += res['pnl']
                    trades_in_symbol += 1
                    
                    # Detailed output for each trade including entry time
                    s = res['stats']
                    self.stdout.write(
                        f"TRADE: {symbol} | Date: {res['date']} | Entry: {res['entry']} at {res['entry_time']} | PnL: {round(res['pnl'], 2)}\n"
                        f"   Breakout -> Vol: {s['vol']} | SMA: {s['sma']} | Multiplier: {s['multiplier']}x | Turnover: {s['turnover']}"
                    )
            
            overall_pnl += symbol_pnl
            total_trades += trades_in_symbol
            time.sleep(0.05)

        self.stdout.write("\n" + "="*60)
        self.stdout.write(self.style.SUCCESS(f"FINAL BACKTEST SUMMARY"))
        self.stdout.write("="*60)
        self.stdout.write(f"Total Stocks: {len(instrument_map)} | Total Trades: {total_trades}")
        self.stdout.write(self.style.SUCCESS(f"Grand Total PnL (Points): {round(overall_pnl, 2)}"))
        self.stdout.write("="*60)