// bo3-rust: Rust's hit marker and headshot sounds when you shoot zombies.
//
// Plays Rust's hit-notify sound to the shooter on each bullet hit, and Rust's headshot sound on head hits and
// headshot kills (aliases bo3_rust_hit_marker / bo3_rust_headshot, made by tools/build.py from
// reference/rust/fx, see tools/extract_rust.py --fx). Hooks the stock zombie damage and death callbacks and
// always returns false, so BO3's own damage handling is unchanged.
//
// Dvar bo3_rust_hitsounds: empty or 1 = on (default), 0 = off.

#using scripts\codescripts\struct;
#using scripts\shared\system_shared;
#using scripts\zm\_zm_spawner;

#insert scripts\shared\shared.gsh;

#namespace bo3_rust_hitsounds;

#define BO3R_HIT_ALIAS		"bo3_rust_hit_marker"
#define BO3R_HEAD_ALIAS		"bo3_rust_headshot"
#define BO3R_DEBOUNCE_MS	50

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
	player PlaySoundToPlayer( alias, player );
}

// self = zombie
function on_zombie_damage( mod, hit_location, hit_origin, player, amount, weapon, direction_vec, tagName, modelName, partName, dFlags, inflictor, chargeLevel )
{
	if ( enabled() && isdefined( player ) && IsPlayer( player ) && is_bullet( mod ) )
	{
		if ( is_head( hit_location ) )
		{
			play( player, BO3R_HEAD_ALIAS, false );
		}
		else
		{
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
	if ( is_bullet( self.damagemod ) )
	{
		if ( is_head( self.damagelocation ) )
		{
			play( attacker, BO3R_HEAD_ALIAS, true );
		}
		else
		{
			play( attacker, BO3R_HIT_ALIAS, false );
		}
	}
}
