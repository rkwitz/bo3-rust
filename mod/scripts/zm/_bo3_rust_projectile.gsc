// bo3-rust: Rust projectile flight for the bows, the crossbow and the nailgun.
//
// BO3 guns are hitscan, and BO3's own projectile physics use the map gravity (800 in/s^2, about 20 m/s^2, so
// arrows would drop almost 3x as much as in Rust). So these weapons are built as projectile weapons whose engine
// projectile is deleted the moment it spawns, and this script flies the arrow instead, with Rust's own numbers and
// Rust's own integration (Projectile.SimulateProjectile, fixed 1/32 s steps):
//     position += velocity * dt
//     velocity += gravity * gravityModifier * dt
//     velocity -= velocity * drag * dt
// Every step is a BulletTrace, so a hit is wherever the arrow really is, including the time it takes to get there.
//
// Per weapon values come from get_rust_projectile_table() in _bo3_rust_data.gsh, which tools/build.py generates
// from reference/rust/<weapon>/weapon_data.json (ammo velocity x weapon velocity scale, gravityModifier, drag,
// damage falloff distances x weapon distanceScale, aim cones, compound bow string bonuses) plus the weapon JSON's
// BO3 damage and the "projectile" block (model, stick time).
//
// Compound bow: like Rust, holding aim draws the string; over stringHoldDurationMax (3 s) velocity, damage and
// damage distance rise by the string bonuses (x2 velocity and damage at full draw). Firing resets the draw.
//
// Damage goes through DoDamage with MOD_RIFLE_BULLET and a hit location ("head" when the arrow lands within
// BO3R_HEAD_RADIUS of the j_head bone), so points, headshot kills, insta-kill and the Rust hit sounds work as for
// bullets. The head multiplier is the weapon's GDT locHead.
//
// Dvar bo3_rust_drop: empty or 1 = Rust flight (default), 0 = no gravity and no drag (arrows still have travel
// time). Read on every shot.

#using scripts\codescripts\struct;
#using scripts\shared\callbacks_shared;
#using scripts\shared\system_shared;

#insert scripts\shared\shared.gsh;

#namespace bo3_rust_projectile;

#insert scripts\zm\_bo3_rust_data.gsh;

#define P_SPEED			0	// in/s
#define P_GRAVITY		1	// in/s^2, downwards
#define P_DRAG			2	// 1/s
#define P_CONE			3	// deg, Rust aimCone
#define P_HIP_CONE		4	// deg, Rust hipAimCone (added when not aiming)
#define P_DAMAGE		5	// BO3 damage at or below P_NEAR
#define P_NEAR			6	// in
#define P_FAR			7	// in
#define P_NEAR_MULT		8
#define P_FAR_MULT		9
#define P_HEAD			10	// head multiplier (GDT locHead)
#define P_DRAW_TIME		11	// s to full draw, 0 = no draw
#define P_DRAW_SPEED	12	// extra velocity fraction at full draw
#define P_DRAW_DAMAGE	13	// extra damage fraction at full draw
#define P_DRAW_DIST		14	// extra falloff distance fraction at full draw
#define P_BREAK			15	// chance the arrow breaks on a world hit
#define P_STICK_TIME	16	// s an arrow stays stuck
#define P_MODEL			17	// xmodel of the flying arrow
#define P_LIFE			18	// s before an arrow that hit nothing is removed

#define BO3R_STEP			0.03125		// Rust's projectile step, 1/32 s
#define BO3R_FRAME			0.05
#define BO3R_VISUAL_BLEND	0.2			// s for the drawn arrow to move from the muzzle onto the eye-line path
#define BO3R_HEAD_RADIUS	7.0
#define BO3R_MAX_STUCK		32

REGISTER_SYSTEM( "bo3_rust_projectile", &__init__, undefined )

function __init__()
{
	start();
}

// Called from bo3_rust_wallbuys::init_all_modules() (REGISTER_SYSTEM doesn't run for mod scripts on stock maps).
function start()
{
	if ( isdefined( level.bo3_rust_projectile ) )
	{
		return;
	}
	level.bo3_rust_projectile = get_rust_projectile_table();
	level.bo3_rust_stuck = [];
	callback::on_spawned( &on_player_spawned );
}

// "rust_crossbow_zm" / "rust_crossbow_upgraded_zm" -> "rust_crossbow"
function table_name( weapon )
{
	if ( !isdefined( weapon ) || !isdefined( weapon.rootweapon ) )
	{
		return undefined;
	}
	name = weapon.rootweapon.name;
	if ( StrEndsWith( name, "_zm" ) )
	{
		name = GetSubStr( name, 0, name.size - 3 );
	}
	if ( StrEndsWith( name, "_upgraded" ) )
	{
		name = GetSubStr( name, 0, name.size - 9 );
	}
	return name;
}

function on_player_spawned()
{
	self notify( "bo3_rust_projectile" );
	self endon( "bo3_rust_projectile" );
	self endon( "disconnect" );

	self thread track_draw();
	while ( true )
	{
		self waittill( "missile_fire", missile, weapon );
		name = table_name( weapon );
		if ( !isdefined( name ) || !isdefined( level.bo3_rust_projectile[ name ] ) )
		{
			continue;
		}
		muzzle = self GetEye();
		if ( isdefined( missile ) )
		{
			// Not deleted here: the stock gametypes/_weapons.gsc handles the same missile_fire notify and sets
			// fields on the missile, which is a script error if it's already gone (crashed the game).
			muzzle = missile.origin;
			missile Hide();
			missile thread delete_next_frame();
		}
		self thread fly( level.bo3_rust_projectile[ name ], weapon, muzzle, missile );
	}
}

function delete_next_frame()
{
	self endon( "death" );
	wait BO3R_FRAME;
	self Delete();
}

// Draw time: the bow is a BO3 charge-shot weapon (hold fire to draw, release to shoot), so the string is held
// while the fire button is down. The shot comes on release, so the held time is kept for a moment after it.
function track_draw()
{
	self endon( "bo3_rust_projectile" );
	self endon( "disconnect" );

	self.bo3_rust_draw_start = undefined;
	self.bo3_rust_draw_held = 0.0;
	self.bo3_rust_draw_release = 0;
	while ( true )
	{
		if ( self AttackButtonPressed() )
		{
			if ( !isdefined( self.bo3_rust_draw_start ) )
			{
				self.bo3_rust_draw_start = GetTime();
			}
		}
		else if ( isdefined( self.bo3_rust_draw_start ) )
		{
			self.bo3_rust_draw_held = ( GetTime() - self.bo3_rust_draw_start ) / 1000.0;
			self.bo3_rust_draw_release = GetTime();
			self.bo3_rust_draw_start = undefined;
		}
		wait BO3R_FRAME;
	}
}

function draw_fraction( p )
{
	if ( p[ P_DRAW_TIME ] <= 0 )
	{
		return 0.0;
	}
	held = 0.0;
	if ( isdefined( self.bo3_rust_draw_start ) )
	{
		held = ( GetTime() - self.bo3_rust_draw_start ) / 1000.0;
	}
	else if ( isdefined( self.bo3_rust_draw_release ) && GetTime() - self.bo3_rust_draw_release <= 300 )
	{
		held = self.bo3_rust_draw_held;
	}
	f = held / p[ P_DRAW_TIME ];
	if ( f > 1.0 )
	{
		f = 1.0;
	}
	return f;
}

// Rust AimConeUtil.GetModifiedAimConeDirection: a random point inside the unit circle, times half the cone, as
// pitch/yaw offsets.
function cone_dir( angles, cone )
{
	x = 0.0;
	y = 0.0;
	if ( cone > 0 )
	{
		while ( true )
		{
			x = RandomFloatRange( -1.0, 1.0 );
			y = RandomFloatRange( -1.0, 1.0 );
			if ( x * x + y * y <= 1.0 )
			{
				break;
			}
		}
	}
	return AnglesToForward( ( angles[0] + x * cone * 0.5, angles[1] + y * cone * 0.5, 0 ) );
}

function fly( p, weapon, muzzle, missile )
{
	self endon( "disconnect" );

	draw = self draw_fraction( p );
	self.bo3_rust_draw_release = 0;	// Rust resets the string after a shot

	cone = p[ P_CONE ];
	if ( self PlayerADS() < 0.5 )
	{
		cone += p[ P_HIP_CONE ];
	}
	dir = cone_dir( self GetPlayerAngles(), cone );

	gravity = ( 0, 0, 0 - p[ P_GRAVITY ] );
	drag = p[ P_DRAG ];
	if ( GetDvarString( "bo3_rust_drop" ) == "0" )
	{
		gravity = ( 0, 0, 0 );
		drag = 0.0;
	}

	pos = self GetEye();
	vel = dir * ( p[ P_SPEED ] * ( 1.0 + p[ P_DRAW_SPEED ] * draw ) );
	offset = muzzle - pos;

	arrow = Spawn( "script_model", muzzle );
	arrow SetModel( p[ P_MODEL ] );
	arrow NotSolid();
	arrow.angles = VectorToAngles( vel );

	travelled = 0.0;
	t = 0.0;
	frame_end = 0.0;
	while ( t < p[ P_LIFE ] )
	{
		frame_end += BO3R_FRAME;
		while ( t < frame_end )
		{
			next = pos + vel * BO3R_STEP;
			tr = BulletTrace( pos, next, true, self );
			// the engine projectile is still at the muzzle for a frame: never hit it
			if ( tr[ "fraction" ] < 1.0 && !( isdefined( missile ) && isdefined( tr[ "entity" ] ) && tr[ "entity" ] == missile ) )
			{
				travelled += Distance( pos, tr[ "position" ] );
				self thread impact( p, weapon, arrow, tr, pos, vel, travelled, draw );
				return;
			}
			travelled += Distance( pos, next );
			pos = next;
			vel = vel + gravity * BO3R_STEP;
			vel = vel - vel * ( drag * BO3R_STEP );
			t += BO3R_STEP;
		}
		blend = 1.0 - t / BO3R_VISUAL_BLEND;
		if ( blend < 0 )
		{
			blend = 0.0;
		}
		arrow MoveTo( pos + offset * blend, BO3R_FRAME );
		arrow RotateTo( VectorToAngles( vel ), BO3R_FRAME );
		wait BO3R_FRAME;
	}
	arrow Delete();
}

function impact( p, weapon, arrow, tr, from, vel, travelled, draw )
{
	hit = tr[ "position" ];
	ent = tr[ "entity" ];
	arrow MoveTo( hit, BO3R_FRAME );
	arrow RotateTo( VectorToAngles( vel ), BO3R_FRAME );

	if ( isdefined( ent ) && self is_enemy( ent ) )
	{
		loc = hit_location( ent, hit );
		dmg = damage_at( p, travelled, draw );
		if ( loc == "head" )
		{
			dmg *= p[ P_HEAD ];
		}
		ent DoDamage( Int( dmg + 0.5 ), from, self, self, loc, "MOD_RIFLE_BULLET", 0, weapon );
		wait BO3R_FRAME;
		if ( isdefined( ent ) && IsAlive( ent ) )
		{
			arrow LinkTo( ent );
			arrow.bo3_rust_on_ent = true;
			stick( arrow, p[ P_STICK_TIME ], ent );
		}
		else
		{
			arrow Delete();
		}
		return;
	}

	if ( isdefined( ent ) || RandomFloat( 1.0 ) < p[ P_BREAK ] )
	{
		wait BO3R_FRAME;
		arrow Delete();
		return;
	}
	stick( arrow, p[ P_STICK_TIME ], undefined );
}

function is_enemy( ent )
{
	if ( ent == self || !IsAlive( ent ) )
	{
		return false;
	}
	if ( !IsActor( ent ) && !IsVehicle( ent ) )
	{
		return false;
	}
	return isdefined( ent.team ) && ent.team != self.team;
}

function hit_location( ent, hit )
{
	if ( IsActor( ent ) )
	{
		head = ent GetTagOrigin( "j_head" );
		if ( isdefined( head ) && Distance( hit, head ) <= BO3R_HEAD_RADIUS && hit[2] >= head[2] - 2.0 )
		{
			return "head";
		}
	}
	return "torso_upper";
}

// Rust Projectile damage falloff: lerp damageMultipliers.x -> .y between damageDistances.x and .y (both already
// scaled by the weapon's distanceScale), relative to the BO3 damage set for close range.
function damage_at( p, travelled, draw )
{
	near = p[ P_NEAR ] * ( 1.0 + p[ P_DRAW_DIST ] * draw );
	far = p[ P_FAR ] * ( 1.0 + p[ P_DRAW_DIST ] * draw );
	mult = p[ P_NEAR_MULT ];
	if ( travelled >= far )
	{
		mult = p[ P_FAR_MULT ];
	}
	else if ( travelled > near && far > near )
	{
		f = ( travelled - near ) / ( far - near );
		mult = p[ P_NEAR_MULT ] + ( p[ P_FAR_MULT ] - p[ P_NEAR_MULT ] ) * f;
	}
	if ( p[ P_NEAR_MULT ] > 0 )
	{
		mult = mult / p[ P_NEAR_MULT ];
	}
	return p[ P_DAMAGE ] * mult * ( 1.0 + p[ P_DRAW_DAMAGE ] * draw );
}

// Keeps at most BO3R_MAX_STUCK arrows in the world; the oldest goes first.
function stick( arrow, time, ent )
{
	level.bo3_rust_stuck[ level.bo3_rust_stuck.size ] = arrow;
	if ( level.bo3_rust_stuck.size > BO3R_MAX_STUCK )
	{
		old = level.bo3_rust_stuck[ 0 ];
		ArrayRemoveIndex( level.bo3_rust_stuck, 0 );
		if ( isdefined( old ) )
		{
			old Delete();
		}
	}
	arrow thread remove_later( time, ent );
}

// Removes the arrow after `time` s, or as soon as the zombie it's stuck in dies.
function remove_later( time, ent )
{
	self endon( "death" );
	end = GetTime() + Int( time * 1000 );
	while ( GetTime() < end )
	{
		if ( isdefined( ent ) && !IsAlive( ent ) )
		{
			break;
		}
		if ( !isdefined( ent ) && isdefined( self.bo3_rust_on_ent ) )
		{
			break;	// the zombie was deleted
		}
		wait 0.25;
	}
	ArrayRemoveValue( level.bo3_rust_stuck, self );
	self Delete();
}
