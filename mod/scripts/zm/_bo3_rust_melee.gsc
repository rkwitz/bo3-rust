// bo3-rust: held Rust melee weapons (Combat Knife pilot, 2026-11-13).
//
// A Rust melee weapon is a BO3 primary weapon (a bullet weapon clone turned into a projectile weapon, built by
// tools/build.py from a mod/weapons/*.json with a "melee" block). The engine "fires" a tag_origin projectile,
// which is hidden and deleted here, so the engine deals no damage. Each swing then does what Rust's BaseMelee does:
// at the swing clip's Strike event (Rust anim event time, from get_rust_melee_table()), a sphere sweep from the
// eye along the aim, Rust's range long and Rust's attack radius wide, hits the nearest zombie in reach with Rust's
// damage (scaled like the guns), unless world geometry is in the way. The script also refills the clip, so a
// melee weapon never reloads.

#using scripts\codescripts\struct;
#using scripts\shared\callbacks_shared;
#using scripts\shared\system_shared;
#using scripts\zm\_bo3_rust_log;
#using scripts\zm\_bo3_rust_hitsounds;
#using scripts\zm\_bo3_rust_projectile;
#using scripts\zm\_bo3_rust_tracers;

#insert scripts\shared\shared.gsh;

#namespace bo3_rust_melee;

#insert scripts\zm\_bo3_rust_data.gsh;

#define M_DAMAGE	0	// BO3 damage per hit
#define M_RANGE		1	// in, Rust maxDistance
#define M_RADIUS	2	// in, Rust attackRadius
#define M_STRIKE	3	// s from the swing start to the Strike event
#define M_CLIP		4	// clip the script keeps full
#define M_HIT_SOUND	5	// Rust strike sound alias played where a swing hits ("" = none)

#define BO3R_MELEE_HEAD_RADIUS	7.0
#define BO3R_MELEE_BODY_RADIUS	10.0
#define BO3R_MELEE_LOG_SWINGS	20

function start()
{
	if ( isdefined( level.bo3_rust_melee ) )
	{
		return;
	}
	level.bo3_rust_melee = get_rust_melee_table();
	level.bo3_rust_melee_swings = 0;
	callback::on_spawned( &on_player_spawned );
}

function row( weapon )
{
	name = bo3_rust_projectile::table_name( weapon );
	if ( !isdefined( name ) )
	{
		return undefined;
	}
	return level.bo3_rust_melee[ name ];
}

function on_player_spawned()
{
	self notify( "bo3_rust_melee" );
	self endon( "bo3_rust_melee" );
	self endon( "disconnect" );

	self thread hide_projectiles();
	while ( true )
	{
		self waittill( "weapon_fired", weapon );
		m = row( weapon );
		if ( !isdefined( m ) )
		{
			continue;
		}
		self SetWeaponAmmoClip( weapon, Int( m[ M_CLIP ] ) );
		self SetWeaponAmmoStock( weapon, Int( m[ M_CLIP ] ) );
		self thread swing( m, weapon );
	}
}

// The engine's projectile for a melee weapon: hidden at once, deleted a frame later (the stock _weapons.gsc sets
// fields on it from the same notify; deleting it now is a script error, see _bo3_rust_projectile.gsc).
function hide_projectiles()
{
	self endon( "bo3_rust_melee" );
	self endon( "disconnect" );
	while ( true )
	{
		self waittill( "missile_fire", missile, weapon );
		if ( isdefined( missile ) && isdefined( row( weapon ) ) )
		{
			missile Hide();
			missile thread bo3_rust_projectile::delete_next_frame();
		}
	}
}

function swing( m, weapon )
{
	self endon( "disconnect" );
	self endon( "death" );
	if ( m[ M_STRIKE ] > 0 )
	{
		wait m[ M_STRIKE ];
	}
	// switched away mid-swing: no hit (Rust cancels the strike when the item is put away)
	if ( self GetCurrentWeapon() != weapon )
	{
		return;
	}
	eye = self GetEye();
	dir = AnglesToForward( self GetPlayerAngles() );
	seg = dir * m[ M_RANGE ];
	hit = undefined;
	best = 2.0;
	loc = "torso_upper";
	team = "axis";
	if ( isdefined( level.zombie_team ) )
	{
		team = level.zombie_team;
	}
	foreach ( z in GetAITeamArray( team ) )
	{
		if ( !isdefined( z ) || !IsAlive( z ) || Distance( eye, z.origin ) > m[ M_RANGE ] + 96 )
		{
			continue;
		}
		head = z GetTagOrigin( "j_head" );
		if ( !isdefined( head ) )
		{
			head = z.origin + ( 0, 0, 64 );
		}
		// head sphere, then the body capsule (feet to neck), both grown by Rust's attack radius
		s = bo3_rust_projectile::seg_capsule( eye, seg, head - ( 0, 0, 0.5 ), ( 0, 0, 1 ), BO3R_MELEE_HEAD_RADIUS + m[ M_RADIUS ] );
		if ( s >= 0 && s < best )
		{
			best = s;
			hit = z;
			loc = "head";
		}
		foot = z.origin + ( 0, 0, 4 );
		neck = head - ( 0, 0, 8 );
		s = bo3_rust_projectile::seg_capsule( eye, seg, foot, neck - foot, BO3R_MELEE_BODY_RADIUS + m[ M_RADIUS ] );
		if ( s >= 0 && s < best - 0.0001 )
		{
			best = s;
			hit = z;
			loc = "torso_upper";
		}
	}
	at = eye + seg;
	if ( isdefined( hit ) )
	{
		at = eye + seg * best;
		target = hit.origin + ( 0, 0, 40 );
		if ( loc == "head" )
		{
			target = hit GetTagOrigin( "j_head" );
		}
		if ( !BulletTracePassed( eye, target, false, hit ) )
		{
			hit = undefined;  // a wall between us and the zombie
		}
	}
	bo3_rust_tracers::seg( eye + dir * 4, at, ( 1, 1, 0.2 ) );
	text = "miss";
	if ( isdefined( hit ) )
	{
		hit DoDamage( Int( m[ M_DAMAGE ] + 0.5 ), eye, self, self, loc, "MOD_MELEE", 0, weapon );
		if ( m[ M_HIT_SOUND ] != "" )
		{
			PlaySoundAtPosition( m[ M_HIT_SOUND ], at );
		}
		if ( bo3_rust_hitsounds::enabled() )
		{
			bo3_rust_hitsounds::play( self, "bo3_rust_hit_marker", false );
		}
		bo3_rust_tracers::mark( at, ( 0.15, 1, 0.15 ) );
		text = "hit " + loc + " for " + Int( m[ M_DAMAGE ] + 0.5 );
	}
	level.bo3_rust_melee_swings++;
	if ( level.bo3_rust_melee_swings <= BO3R_MELEE_LOG_SWINGS )
	{
		bo3_rust_log::log( "melee " + weapon.name + ": " + text );
	}
}
