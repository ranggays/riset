import { createServerSupabaseClient } from "@/lib/supabase/server";
import { redirect } from "next/navigation";
import { connection } from "next/server";
export default async function AuthProtected(
    {children}: {children: React.ReactNode}
){
    await connection();
    
    const supabase = await createServerSupabaseClient();
    const { data: { user }, error} = await supabase.auth.getUser();

    if(!user || error) redirect("/login");

    return children;
}