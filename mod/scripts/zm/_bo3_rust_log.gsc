// bo3-rust: the mod's log.
//
// bo3_rust_log::log( "text" ) sends a line three ways:
//   1. IPrintLn (PrintLn is dev-only and rejected by the retail game) with a "bo3-rust:" prefix. The retail game writes no log file, but its console text goes
//      to Windows' debug output, which tools/bo3_console.py records to build/logs/bo3_console_<date>.txt.
//   2. An on-screen panel (top left) with the last BO3R_LOG_LINES lines, plus live movement values (one per line),
//      so there's always something to screenshot. F8 toggles it (bind in zm_mod.cfg; dvar bo3_rust_panel 0/1).
//
// Each SetText with a new string uses one of the game's limited localized-string slots, so the panel only sets
// text when a line is added (not every frame), and the live numbers use SetValue, which uses no slot.

#using scripts\codescripts\struct;
#using scripts\shared\callbacks_shared;
#using scripts\shared\flag_shared;

#insert scripts\shared\shared.gsh;

#namespace bo3_rust_log;

#define BO3R_LOG_LINES		10
#define BO3R_LOG_MAX		60		// lines kept in total; after that only the console gets them (string slots)
#define BO3R_LOG_X			6
#define BO3R_LOG_Y			110
#define BO3R_LOG_ROW		11

function init()
{
	if ( IS_TRUE( level.bo3_rust_log_started ) )
	{
		return;
	}
	level.bo3_rust_log_started = true;
	if ( !isdefined( level.bo3_rust_log ) )
	{
		level.bo3_rust_log = [];
	}
	level.bo3_rust_log_count = 0;
	if ( GetDvarString( "bo3_rust_panel" ) == "" )
	{
		SetDvar( "bo3_rust_panel", "1" );
	}
	callback::on_spawned( &on_player_spawned );
	foreach ( player in GetPlayers() )
	{
		player thread on_player_spawned();
	}
	// persistence test: does an archived (seta) dvar set here survive in players\ after quitting?
	SetDvar( "bo3_rust_logtest", "hello " + GetTime() );
	log( "log started" );
}

function log( text )
{
	IPrintLn( "bo3-rust: " + text );
	if ( !isdefined( level.bo3_rust_log ) )
	{
		level.bo3_rust_log = [];
	}
	if ( !isdefined( level.bo3_rust_log_count ) )
	{
		level.bo3_rust_log_count = 0;
	}
	if ( level.bo3_rust_log_count >= BO3R_LOG_MAX )
	{
		return;
	}
	level.bo3_rust_log_count++;
	secs = Int( GetTime() / 1000 );
	level.bo3_rust_log[ level.bo3_rust_log.size ] = "" + secs + "s  " + text;
	if ( level.bo3_rust_log.size > BO3R_LOG_LINES )
	{
		trimmed = [];
		for ( i = level.bo3_rust_log.size - BO3R_LOG_LINES; i < level.bo3_rust_log.size; i++ )
		{
			trimmed[ trimmed.size ] = level.bo3_rust_log[ i ];
		}
		level.bo3_rust_log = trimmed;
	}
	level notify( "bo3_rust_log_changed" );
}

function text_elem( x, y, scale )
{
	t = NewClientHudElem( self );
	t.horzAlign = "left";
	t.vertAlign = "top";
	t.alignX = "left";
	t.alignY = "top";
	t.x = x;
	t.y = y;
	t.fontscale = scale;
	t.foreground = true;
	t.hidewheninmenu = true;
	t.alpha = 0;
	return t;
}

function on_player_spawned()
{
	self endon( "disconnect" );
	self notify( "bo3_rust_log_panel" );
	self endon( "bo3_rust_log_panel" );

	if ( !isdefined( self.bo3_rust_log_elems ) )
	{
		self.bo3_rust_log_elems = [];
		for ( i = 0; i < BO3R_LOG_LINES; i++ )
		{
			self.bo3_rust_log_elems[ i ] = self text_elem( BO3R_LOG_X, BO3R_LOG_Y + i * BO3R_LOG_ROW, 1.0 );
		}
		// live movement values, one per line: a fixed caption and a number (SetValue needs no string slot)
		y = BO3R_LOG_Y + BO3R_LOG_LINES * BO3R_LOG_ROW + 4;
		captions = array( "move scale", "player gravity", "sprinting", "jump_height", "bg_gravity" );
		self.bo3_rust_live_caption = [];
		self.bo3_rust_live = [];
		for ( i = 0; i < captions.size; i++ )
		{
			self.bo3_rust_live_caption[ i ] = self text_elem( BO3R_LOG_X, y + i * BO3R_LOG_ROW, 1.0 );
			self.bo3_rust_live_caption[ i ] SetText( captions[ i ] );
			self.bo3_rust_live[ i ] = self text_elem( BO3R_LOG_X + 90, y + i * BO3R_LOG_ROW, 1.0 );
		}
	}
	self thread refresh_text();

	while ( true )
	{
		shown = GetDvarString( "bo3_rust_panel" ) != "0";
		alpha = 0;
		if ( shown )
		{
			alpha = 0.9;
		}
		foreach ( e in self.bo3_rust_log_elems )
		{
			e.alpha = alpha;
		}
		foreach ( e in self.bo3_rust_live_caption )
		{
			e.alpha = alpha;
		}
		foreach ( e in self.bo3_rust_live )
		{
			e.alpha = alpha;
		}
		if ( shown )
		{
			self.bo3_rust_live[0] SetValue( get_or( self.rust_move_scale, -1 ) );
			self.bo3_rust_live[1] SetValue( get_or( self.rust_gravity, -1 ) );
			sprinting = 0;
			if ( self IsSprinting() )
			{
				sprinting = 1;
			}
			self.bo3_rust_live[2] SetValue( sprinting );
			self.bo3_rust_live[3] SetValue( GetDvarFloat( "jump_height" ) );
			self.bo3_rust_live[4] SetValue( GetDvarFloat( "bg_gravity" ) );
		}
		wait 0.5;
	}
}

// -1 on the panel means "not set yet"
function get_or( value, fallback )
{
	if ( isdefined( value ) )
	{
		return value;
	}
	return fallback;
}

function refresh_text()
{
	self endon( "disconnect" );
	self endon( "bo3_rust_log_panel" );
	while ( true )
	{
		for ( i = 0; i < BO3R_LOG_LINES; i++ )
		{
			if ( i < level.bo3_rust_log.size )
			{
				self.bo3_rust_log_elems[ i ] SetText( level.bo3_rust_log[ i ] );
			}
			else
			{
				self.bo3_rust_log_elems[ i ] SetText( "" );
			}
		}
		level waittill( "bo3_rust_log_changed" );
	}
}
