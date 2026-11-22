// bo3-rust: Rust's hit marker and headshot sounds when you shoot zombies.
//
// Plays Rust's hit-notify sound to the shooter on each bullet hit, and Rust's headshot sound on head hits and
// headshot kills (aliases bo3_rust_hit_marker / bo3_rust_headshot, made by tools/build.py from
// reference/rust/fx, see tools/extract_rust.py --fx). Hooks the stock zombie damage and death callbacks and
// always returns false, so BO3's own damage handling is unchanged.
//
// BO3's own zombie hit sound ("zmb_hit_alert", zm_audio::sndPlayerHitAlert) only plays when a map sets
// level.sndZHDAudio, which many stock maps do. While our sounds are on we keep that flag off, so you only hear Rust's.
//
// Body hits: Ryan heard the headshot sound but never the body hit marker, so the stock damage callback isn't
// reliable for every hit. Each zombie also gets a thread on the engine's "damage" notify; after the frame ends it
// plays the hit marker if the callback didn't already play a sound for that hit. The first hit through each path
// is logged ("hitsounds: ... via callback|notify") so the log shows which one works.
//
// Dvar bo3_rust_hitsounds: empty or 1 = on (default), 0 = off.

#using scripts\codescripts\struct;
#using scripts\shared\system_shared;
#using scripts\shared\spawner_shared;
#using scripts\zm\_bo3_rust_log;
#using scripts\zm\_zm_spawner;

#insert scripts\shared\shared.gsh;

#namespace bo3_rust_hitsounds;

#define BO3R_HIT_ALIAS		"bo3_rust_hit_marker"
#define BO3R_HEAD_ALIAS		"bo3_rust_headshot"
#define BO3R_DEBOUNCE_MS	50
#define BO3R_HEAD_SPHERE	7.0		// in around j_head, the same head test the script bullets use (_bo3_rust_projectile.gsc)

REGISTER_SYSTEM_EX( "bo3_rust_hitsounds", &__init__, &__main__, undefined )

function __init__()
{
}

function __main__()
{
	if ( isdefined( level.bo3_rust_hitsounds_started ) )
	{
		return;
	}
	level.bo3_rust_hitsounds_started = true;
	zm_spawner::register_zombie_damage_callback( &on_zombie_damage );
	zm_spawner::register_zombie_death_event_callback( &on_zombie_death );
	spawner::add_archetype_spawn_function( "zombie", &watch_damage );
	team = ( isdefined( level.zombie_team ) ? level.zombie_team : "axis" );
	foreach ( ai in GetAITeamArray( team ) )
	{
		ai thread watch_damage();
	}
	level thread mute_stock_hit_alert();
}

// Maps set level.sndZHDAudio in their own main, which can run after us, so keep putting it back.
function mute_stock_hit_alert()
{
	level endon( "end_game" );
	while ( true )
	{
		if ( enabled() )
		{
			level.sndZHDAudio = false;
		}
		wait 0.5;
	}
}

function enabled()
{
	return GetDvarString( "bo3_rust_hitsounds" ) != "0";
}

function is_bullet( mod )
{
	return isdefined( mod ) && ( mod == "MOD_PISTOL_BULLET" || mod == "MOD_RIFLE_BULLET" || mod == "MOD_HEAD_SHOT" );
}

function is_head( loc )
{
	return isdefined( loc ) && ( loc == "head" || loc == "helmet" || loc == "neck" );
}

function play( player, alias, force )
{
	now = GetTime();
	if ( !force && isdefined( player.bo3_rust_hit_time ) && now < player.bo3_rust_hit_time )
	{
		return;
	}
	player.bo3_rust_hit_time = now + BO3R_DEBOUNCE_MS;
	player.bo3_rust_hit_played = now;
	player PlaySoundToPlayer( alias, player );
}

function log_once( key, text )
{
	if ( !isdefined( level.bo3_rust_hitsounds_logged ) )
	{
		level.bo3_rust_hitsounds_logged = [];
	}
	if ( !isdefined( level.bo3_rust_hitsounds_logged[ key ] ) )
	{
		level.bo3_rust_hitsounds_logged[ key ] = true;
		bo3_rust_log::log( "hitsounds: " + text );
	}
}

function name_is_head( name )
{
	if ( !isdefined( name ) || !IsString( name ) )
	{
		return false;
	}
	return IsSubStr( name, "head" ) || IsSubStr( name, "neck" ) || IsSubStr( name, "helmet" );
}

// self = zombie. One head rule for every gun: the engine's own head result (MOD_HEAD_SHOT, a head bone name in any
// slot, a head damage location) or the hit point inside the script bullets' head sphere around j_head.
function hit_is_head( mod, point, n1, n2, n3 )
{
	if ( mod == "MOD_HEAD_SHOT" || name_is_head( n1 ) || name_is_head( n2 ) || name_is_head( n3 ) )
	{
		return true;
	}
	if ( isdefined( self.damagelocation ) && is_head( self.damagelocation ) )
	{
		return true;
	}
	if ( isdefined( point ) )
	{
		h = self GetTagOrigin( "j_head" );
		if ( isdefined( h ) )
		{
			// same skull centre as _bo3_rust_projectile.gsc head_centre(): eye height above j_head (the skull base)
			e = self GetTagOrigin( "tag_eye" );
			if ( isdefined( e ) && e[2] > h[2] )
			{
				h = ( h[0], h[1], e[2] );
			}
			else
			{
				h = h + ( 0, 0, 3 );
			}
		}
		if ( isdefined( h ) && Distance( point, h ) <= BO3R_HEAD_SPHERE )
		{
			return true;
		}
	}
	return false;
}

function name_text( n )
{
	if ( !isdefined( n ) )
	{
		return "-";
	}
	if ( IsString( n ) )
	{
		return "'" + n + "'";
	}
	return "?";
}

// self = player. First hit per gun: what the engine passed and what we decided.
function log_hit( mod, n1, n2, n3, head )
{
	w = self GetCurrentWeapon();
	wname = "?";
	if ( isdefined( w ) )
	{
		wname = w.name;
	}
	result = "body";
	if ( head )
	{
		result = "head";
	}
	log_once( "w_" + wname, wname + " mod " + mod + " names " + name_text( n1 ) + " " + name_text( n2 ) + " " + name_text( n3 ) + " -> " + result );
}

// self = zombie. Fallback for hits the damage callback never reports.
function watch_damage()
{
	self endon( "death" );
	if ( isdefined( self.bo3_rust_hit_watch ) )
	{
		return;
	}
	self.bo3_rust_hit_watch = true;
	while ( true )
	{
		// stock scripts read this notify with the bone in either the 6th or 7th slot, so all three names are tested
		self waittill( "damage", amount, attacker, direction_vec, point, mod, tagName, modelName, partName );
		if ( !enabled() || !isdefined( attacker ) || !IsPlayer( attacker ) || !is_bullet( mod ) )
		{
			continue;
		}
		now = GetTime();
		head = self hit_is_head( mod, point, tagName, modelName, partName );
		self.bo3_rust_head_hit_time = now;	// for on_zombie_death: this thread ends on a kill before it plays
		self.bo3_rust_head_hit = head;
		attacker log_hit( mod, tagName, modelName, partName, head );
		waittillframeend;
		if ( isdefined( attacker.bo3_rust_hit_played ) && attacker.bo3_rust_hit_played >= now )
		{
			continue;	// the callback or the projectile script already played this hit
		}
		if ( head )
		{
			log_once( "nh", "head hit via notify" );
			play( attacker, BO3R_HEAD_ALIAS, false );
		}
		else
		{
			log_once( "nb", "body hit via notify" );
			play( attacker, BO3R_HIT_ALIAS, false );
		}
	}
}

// self = zombie
function on_zombie_damage( mod, hit_location, hit_origin, player, amount, weapon, direction_vec, tagName, modelName, partName, dFlags, inflictor, chargeLevel )
{
	if ( enabled() && isdefined( player ) && IsPlayer( player ) && is_bullet( mod ) )
	{
		level.sndZHDAudio = false;	// BO3's hit alert checks this flag on every hit
		if ( is_head( hit_location ) )
		{
			log_once( "ch", "head hit via callback" );
			play( player, BO3R_HEAD_ALIAS, false );
		}
		else
		{
			log_once( "cb", "body hit via callback (" + ( isdefined( hit_location ) ? hit_location : "?" ) + ")" );
			play( player, BO3R_HIT_ALIAS, false );
		}
	}
	return false;	// never consume the damage
}

// self = zombie
function on_zombie_death( attacker )
{
	if ( !enabled() || !isdefined( attacker ) || !IsPlayer( attacker ) )
	{
		return;
	}
	head_now = false;
	if ( isdefined( self.bo3_rust_head_hit_time ) && self.bo3_rust_head_hit_time == GetTime() )
	{
		head_now = self.bo3_rust_head_hit;
	}
	if ( is_bullet( self.damagemod ) || head_now )
	{
		if ( head_now || is_head( self.damagelocation ) )
		{
			play( attacker, BO3R_HEAD_ALIAS, true );
		}
		else
		{
			play( attacker, BO3R_HIT_ALIAS, false );
		}
	}
}
